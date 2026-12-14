use std::collections::HashSet;
use std::fs;
use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::process::{Child, Command};
use std::sync::{Mutex, OnceLock};

static LOCAL_ENGINE_PROCESS: Mutex<Option<Child>> = Mutex::new(None);
static ENGINE_AUTH_TOKEN: OnceLock<String> = OnceLock::new();
static APPROVED_MATERIAL_PATHS: OnceLock<Mutex<HashSet<PathBuf>>> = OnceLock::new();

const MAX_MATERIAL_READ_BYTES: u64 = 50 * 1024 * 1024;
const ALLOWED_MATERIAL_EXTS: &[&str] = &["docx", "xlsx", "csv", "md", "txt", "pdf"];

fn approved_paths() -> &'static Mutex<HashSet<PathBuf>> {
    APPROVED_MATERIAL_PATHS.get_or_init(|| Mutex::new(HashSet::new()))
}

fn generate_session_token() -> String {
    use std::collections::hash_map::RandomState;
    use std::hash::{BuildHasher, Hasher};
    use std::time::{SystemTime, UNIX_EPOCH};

    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let pid = std::process::id() as u128;
    let mut out = String::with_capacity(64);
    for round in 0u64..4 {
        let mut h = RandomState::new().build_hasher();
        h.write_u128(now ^ (pid << 32) ^ ((round as u128) << 64));
        let v1 = h.finish();
        let mut h2 = RandomState::new().build_hasher();
        h2.write_u64(v1.rotate_left((round as u32 * 13) + 7));
        let v2 = h2.finish();
        out.push_str(&format!("{:016x}", v1 ^ v2));
    }
    out
}

fn current_engine_token() -> &'static str {
    ENGINE_AUTH_TOKEN.get_or_init(generate_session_token).as_str()
}

fn is_unc_or_device_path(raw: &str) -> bool {
    raw.starts_with("\\\\") || raw.starts_with("//") || raw.starts_with("\\\\?\\")
}

fn has_allowed_material_ext(path: &Path) -> bool {
    path.extension()
        .and_then(|e| e.to_str())
        .map(|e| ALLOWED_MATERIAL_EXTS.contains(&e.to_ascii_lowercase().as_str()))
        .unwrap_or(false)
}

fn kill_engine_process() {
    if let Ok(mut lock) = LOCAL_ENGINE_PROCESS.lock() {
        if let Some(mut child) = lock.take() {
            let pid = child.id();
            log_debug(&format!("[kill_engine_process] killing engine process tree for PID {}", pid));
            #[cfg(windows)]
            {
                use std::os::windows::process::CommandExt;
                const CREATE_NO_WINDOW: u32 = 0x08000000;
                // PyInstaller onefile 会先启动引导进程再派生真实 Python 子进程，
                // 必须使用 taskkill /F /T 强杀整棵子进程树，防止遗留后台孤儿进程与文件句柄锁定
                let _ = Command::new("taskkill")
                    .args(["/F", "/T", "/PID", &pid.to_string()])
                    .creation_flags(CREATE_NO_WINDOW)
                    .status();
            }
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

fn find_engine_binary() -> Option<PathBuf> {
    // 在开发调试环境（tauri dev，启用 debug_assertions）中，严禁加载任何预打包的静态旧二进制，
    // 防止覆盖当前工作区实时修改的 Python 源代码！
    if cfg!(debug_assertions) {
        log_debug("[find_engine_binary] debug mode active: skipping static engine binaries to use live Python source code");
        return None;
    }

    let binary_name = if cfg!(windows) {
        "fairyreport-engine.exe"
    } else {
        "fairyreport-engine"
    };

    // 1. 优先在当前正在运行的可执行程序同级目录下寻找（便携绿色解压包）
    if let Ok(current_exe) = std::env::current_exe() {
        if let Some(parent) = current_exe.parent() {
            let candidate = parent.join(binary_name);
            if candidate.exists() {
                return Some(candidate);
            }
            let sidecar_candidate = parent.join("binaries").join(binary_name);
            if sidecar_candidate.exists() {
                return Some(sidecar_candidate);
            }
        }
    }

    None
}

fn log_debug(msg: &str) {
    if let Ok(dir) = state_dir() {
        let _ = fs::create_dir_all(&dir);
        let log_file = dir.join("fairyreport.log");
        if let Ok(mut f) = fs::OpenOptions::new().create(true).append(true).open(log_file) {
            use std::io::Write;
            let _ = writeln!(f, "{}", msg);
        }
    }
}

/// 启动本地独立 Python 引擎（保留系统完整环境变量，Windows 下不弹控制台黑框）
#[tauri::command]
fn start_local_engine(port: u16) -> Result<String, String> {
    log_debug(&format!("[start_local_engine] requested on port {}", port));
    kill_engine_process();

    let engine_bin = match find_engine_binary() {
        Some(bin) => {
            log_debug(&format!("[start_local_engine] found binary at {:?}", bin));
            bin
        }
        None => {
            log_debug("[start_local_engine] error: find_engine_binary returned None");
            return Err("未找到本地独立引擎二进制程序(fairyreport-engine)".to_string());
        }
    };

    let data_dir = state_dir()?;
    let mut cmd = Command::new(&engine_bin);
    cmd.arg("--port").arg(port.to_string());
    cmd.env("ENGINE_DATA_DIR", &data_dir);
    cmd.env("ENGINE_AUTH_TOKEN", current_engine_token());
    log_debug(&format!("[start_local_engine] using data_dir: {:?}", data_dir));

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x08000000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }

    match cmd.spawn() {
        Ok(child) => {
            log_debug(&format!("[start_local_engine] spawned engine PID: {}", child.id()));
            if let Ok(mut lock) = LOCAL_ENGINE_PROCESS.lock() {
                *lock = Some(child);
            }
            Ok(format!("引擎已启动，路径: {:?}", engine_bin))
        }
        Err(e) => {
            log_debug(&format!("[start_local_engine] spawn failed: {}", e));
            Err(format!("启动本地独立引擎失败: {}", e))
        }
    }
}

/// 返回本次会话的随机本地引擎鉴权令牌（仅限本应用 WebView IPC 读取）
#[tauri::command]
fn get_engine_auth_token() -> String {
    current_engine_token().to_string()
}

/// 仅开发模式允许：以固定安全参数拉起本地源码 uvicorn 引擎（杜绝 WebView 任意 python 参数执行）
#[tauri::command]
fn start_dev_python_engine(port: u16, cwd: String) -> Result<String, String> {
    #[cfg(not(debug_assertions))]
    {
        let _ = (port, cwd);
        return Err("生产构建禁止回退拉起系统 Python".to_string());
    }
    #[cfg(debug_assertions)]
    {
        log_debug(&format!("[start_dev_python_engine] requested on port {}", port));
        kill_engine_process();
        let data_dir = state_dir()?;
        let mut cmd = Command::new("python");
        cmd.args([
            "-m",
            "uvicorn",
            "engine.app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            &port.to_string(),
        ])
        .current_dir(&cwd)
        .env("ENGINE_DATA_DIR", &data_dir)
        .env("ENGINE_AUTH_TOKEN", current_engine_token());

        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x08000000;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        match cmd.spawn() {
            Ok(child) => {
                log_debug(&format!("[start_dev_python_engine] spawned PID: {}", child.id()));
                if let Ok(mut lock) = LOCAL_ENGINE_PROCESS.lock() {
                    *lock = Some(child);
                }
                Ok(format!("开发模式引擎已启动（端口 {}）", port))
            }
            Err(e) => Err(format!("启动开发模式引擎失败: {}", e)),
        }
    }
}

/// 停止本地独立 Python 引擎
#[tauri::command]
fn stop_local_engine() -> Result<(), String> {
    log_debug("[stop_local_engine] called");
    kill_engine_process();
    Ok(())
}

/// 接收来自前端 JS 的日志输出
#[tauri::command]
fn log_from_js(msg: String) -> Result<(), String> {
    log_debug(&format!("[JS] {}", msg));
    Ok(())
}

/// 检查指定端口上的引擎是否健康就绪（直接发起 TCP 请求，不受 WebView/CORS/URL Scope 限制）
#[tauri::command]
fn check_engine_health(port: u16) -> Result<bool, String> {
    use std::io::{Read, Write};
    use std::net::{SocketAddr, TcpStream};
    use std::time::Duration;

    let addr: SocketAddr = match format!("127.0.0.1:{}", port).parse() {
        Ok(a) => a,
        Err(e) => return Err(format!("地址解析失败: {}", e)),
    };

    let mut stream = match TcpStream::connect_timeout(&addr, Duration::from_millis(500)) {
        Ok(s) => s,
        Err(_) => return Ok(false),
    };

    let _ = stream.set_read_timeout(Some(Duration::from_millis(1000)));
    let req = format!("GET /health HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nConnection: close\r\n\r\n", port);
    if stream.write_all(req.as_bytes()).is_err() {
        return Ok(false);
    }

    let mut buf = [0u8; 512];
    match stream.read(&mut buf) {
        Ok(n) if n > 0 => {
            let resp = String::from_utf8_lossy(&buf[..n]);
            let ok = resp.contains("200 OK") || resp.contains("\"status\":\"ok\"");
            if ok {
                log_debug(&format!("[check_engine_health] port {} is ready (200 OK)", port));
            }
            Ok(ok)
        }
        _ => Ok(false),
    }
}

/// 数据目录：优先检测是否为便携绿色模式（exe 同级存在 .portable 标记或 data 目录），否则使用 %LOCALAPPDATA%/EngConsultSystem。
fn state_dir() -> Result<PathBuf, String> {
    if let Ok(current_exe) = std::env::current_exe() {
        if let Some(parent) = current_exe.parent() {
            let portable_flag = parent.join(".portable");
            let portable_data = parent.join("data");
            if portable_flag.exists() || portable_data.exists() {
                let _ = fs::create_dir_all(&portable_data);
                return Ok(portable_data);
            }
        }
    }
    let local = std::env::var("LOCALAPPDATA").map_err(|_| "LOCALAPPDATA 未设置".to_string())?;
    Ok(PathBuf::from(local).join("EngConsultSystem"))
}

fn state_path() -> Result<PathBuf, String> {
    Ok(state_dir()?.join("desktop-state.json"))
}

/// 选空闲端口：绑定 127.0.0.1:0 取系统分配端口，随即释放。
#[tauri::command]
fn pick_free_port() -> Result<u16, String> {
    let listener = TcpListener::bind("127.0.0.1:0").map_err(|e| e.to_string())?;
    let port = listener.local_addr().map_err(|e| e.to_string())?.port();
    drop(listener);
    log_debug(&format!("[pick_free_port] allocated port {}", port));
    Ok(port)
}

/// 引擎子进程工作目录：仅开发模式下返回项目根目录，生产模式返回程序目录（不泄露构建机路径）。
#[tauri::command]
fn engine_cwd() -> Result<String, String> {
    #[cfg(debug_assertions)]
    {
        let manifest = env!("CARGO_MANIFEST_DIR");
        let p = std::path::Path::new(manifest);
        let repo = p.parent().and_then(|x| x.parent()).unwrap_or(p);
        return Ok(repo.to_string_lossy().to_string());
    }
    #[cfg(not(debug_assertions))]
    {
        let exe = std::env::current_exe().map_err(|e| e.to_string())?;
        let dir = exe.parent().unwrap_or_else(|| Path::new("."));
        Ok(dir.to_string_lossy().to_string())
    }
}

/// 读取持久化状态文件；不存在返回空串，自动剥除 UTF-8 BOM 防止 JSON.parse 异常。
#[tauri::command]
fn read_state() -> Result<String, String> {
    let path = state_path()?;
    if !path.exists() {
        log_debug("[read_state] state file does not exist");
        return Ok(String::new());
    }
    log_debug(&format!("[read_state] read state from {:?}", path));
    let content = fs::read_to_string(path).map_err(|e| e.to_string())?;
    let sanitized = content.trim_start_matches('\u{feff}').to_string();
    Ok(sanitized)
}

/// 写入持久化状态文件（便携模式位于 exe 同级 data 目录，否则位于用户私有 %LOCALAPPDATA%/EngConsultSystem，ACL 继承为仅当前用户）。
#[tauri::command]
fn write_state(content: String) -> Result<(), String> {
    let dir = state_dir()?;
    fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let path = state_path()?;
    fs::write(path, content).map_err(|e| e.to_string())
}

/// 通过原生文件对话框选取工程底稿，并将用户授权的规范化路径登记入白名单。
#[tauri::command]
fn pick_material_files(app: tauri::AppHandle) -> Result<Vec<String>, String> {
    use tauri_plugin_dialog::DialogExt;

    let picked = app
        .dialog()
        .file()
        .add_filter(
            "支持的文件 (*.docx, *.xlsx, *.csv, *.md, *.txt, *.pdf)",
            ALLOWED_MATERIAL_EXTS,
        )
        .blocking_pick_files();

    let Some(files) = picked else {
        return Ok(Vec::new());
    };

    let mut out = Vec::new();
    let mut guard = approved_paths().lock().map_err(|_| "路径白名单锁异常".to_string())?;
    for fp in files {
        let Ok(pb) = fp.into_path() else {
            continue;
        };
        let raw_str = pb.to_string_lossy().to_string();
        if is_unc_or_device_path(&raw_str) || !has_allowed_material_ext(&pb) {
            continue;
        }
        if let Ok(canon) = fs::canonicalize(&pb) {
            guard.insert(canon);
            out.push(raw_str);
        }
    }
    Ok(out)
}

/// 读取经用户对话框授权的工程底稿二进制流（限制扩展名、50 MB 上限，以原生二进制 Response 返回防 JSON 膨胀）
#[tauri::command]
fn read_file_binary(path: String) -> Result<tauri::ipc::Response, String> {
    let trimmed = path.trim();
    if trimmed.is_empty() || is_unc_or_device_path(trimmed) {
        return Err("拒绝读取非法或网络共享路径".to_string());
    }
    let pb = PathBuf::from(trimmed);
    if !has_allowed_material_ext(&pb) {
        return Err("仅允许读取受支持的文档格式".to_string());
    }
    let canon = fs::canonicalize(&pb).map_err(|e| format!("无法访问目标文件: {}", e))?;
    let is_approved = approved_paths()
        .lock()
        .map_err(|_| "路径白名单锁异常".to_string())?
        .contains(&canon);
    if !is_approved {
        return Err("拒绝读取未经文件选择器授权的本地路径".to_string());
    }
    let meta = fs::metadata(&canon).map_err(|e| format!("读取文件属性失败: {}", e))?;
    if !meta.is_file() {
        return Err("目标路径不是普通文件".to_string());
    }
    if meta.len() > MAX_MATERIAL_READ_BYTES {
        return Err("单个资料文件超过 50 MB 大小上限".to_string());
    }
    let bytes = fs::read(&canon).map_err(|e| format!("读取文件失败: {}", e))?;
    Ok(tauri::ipc::Response::new(bytes))
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_http::init())
        .plugin(tauri_plugin_dialog::init())
        .on_window_event(|_window, event| {
            match event {
                tauri::WindowEvent::CloseRequested { .. } | tauri::WindowEvent::Destroyed => {
                    kill_engine_process();
                }
                _ => {}
            }
        })
        .invoke_handler(tauri::generate_handler![
            pick_free_port,
            engine_cwd,
            read_state,
            write_state,
            pick_material_files,
            read_file_binary,
            start_local_engine,
            start_dev_python_engine,
            stop_local_engine,
            get_engine_auth_token,
            check_engine_health,
            log_from_js,
        ])
        .build(tauri::generate_context!())
        .expect("error while running desktop application");

    app.run(|_app_handle, event| {
        match event {
            tauri::RunEvent::ExitRequested { .. } | tauri::RunEvent::Exit => {
                kill_engine_process();
            }
            _ => {}
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[cfg(debug_assertions)]
    #[test]
    fn test_find_engine_skipped_in_debug() {
        assert!(
            find_engine_binary().is_none(),
            "Debug build should skip standalone binary and fall back to source uvicorn"
        );
    }

    #[cfg(not(debug_assertions))]
    #[test]
    #[ignore = "requires packaged fairyreport-engine binary"]
    fn test_find_engine() {
        let bin = find_engine_binary();
        println!("Found engine binary: {:?}", bin);
        assert!(bin.is_some(), "Engine binary should be found");
    }

    #[cfg(not(debug_assertions))]
    #[test]
    #[ignore = "requires packaged fairyreport-engine binary"]
    fn test_start_and_stop_engine() {
        let res = start_local_engine(8035);
        println!("start_local_engine result: {:?}", res);
        assert!(res.is_ok());

        // Wait a brief moment and verify child is stored
        let has_child = {
            let lock = LOCAL_ENGINE_PROCESS.lock().unwrap();
            lock.is_some()
        };
        assert!(has_child, "Engine child process should be stored in mutex");

        let stop_res = stop_local_engine();
        assert!(stop_res.is_ok());
    }

    #[test]
    fn test_state_dir() {
        let dir = state_dir().expect("state_dir should succeed");
        println!("State dir: {:?}", dir);
        assert!(!dir.as_os_str().is_empty());
    }

    #[test]
    fn test_portable_detection() {
        let exe = std::env::current_exe().unwrap();
        let parent = exe.parent().unwrap();
        let portable_flag = parent.join(".portable");
        let portable_data = parent.join("data");
        let _ = fs::write(&portable_flag, "");
        let dir = state_dir().expect("state_dir should succeed in portable mode");
        assert_eq!(dir, portable_data);
        let _ = fs::remove_file(&portable_flag);
        let _ = fs::remove_dir_all(&portable_data);
    }
}
