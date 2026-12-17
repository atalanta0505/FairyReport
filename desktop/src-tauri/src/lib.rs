use std::collections::HashSet;
use std::fs;
use std::io::Write;
use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Mutex, OnceLock};
use std::time::{SystemTime, UNIX_EPOCH};

use tauri::Manager;

static LOCAL_ENGINE_PROCESS: Mutex<Option<Child>> = Mutex::new(None);
static ENGINE_AUTH_TOKEN: OnceLock<String> = OnceLock::new();
static ENGINE_INSTANCE_NONCE: OnceLock<String> = OnceLock::new();
static APPROVED_MATERIAL_PATHS: OnceLock<Mutex<HashSet<PathBuf>>> = OnceLock::new();

#[cfg(windows)]
static ENGINE_JOB_HANDLE: OnceLock<usize> = OnceLock::new();

const MAX_MATERIAL_READ_BYTES: u64 = 50 * 1024 * 1024;
const MAX_LOG_FILE_BYTES: u64 = 5 * 1024 * 1024;
const ALLOWED_MATERIAL_EXTS: &[&str] = &["docx", "xlsx", "csv", "md", "txt", "pdf"];
const DPAPI_PREFIX: &str = "dpapi:";

fn approved_paths() -> &'static Mutex<HashSet<PathBuf>> {
    APPROVED_MATERIAL_PATHS.get_or_init(|| Mutex::new(HashSet::new()))
}

fn fill_csprng(buf: &mut [u8]) -> Result<(), String> {
    #[cfg(windows)]
    {
        use windows_sys::Win32::Security::Cryptography::{
            BCryptGenRandom, BCRYPT_USE_SYSTEM_PREFERRED_RNG,
        };
        let status = unsafe {
            BCryptGenRandom(
                std::ptr::null_mut(),
                buf.as_mut_ptr(),
                buf.len() as u32,
                BCRYPT_USE_SYSTEM_PREFERRED_RNG,
            )
        };
        if status == 0 {
            return Ok(());
        }
        Err(format!("BCryptGenRandom failed: 0x{:08x}", status as u32))
    }
    #[cfg(not(windows))]
    {
        use std::io::Read;
        let mut f = fs::File::open("/dev/urandom").map_err(|e| e.to_string())?;
        f.read_exact(buf).map_err(|e| e.to_string())
    }
}

fn generate_random_hex_32() -> String {
    let mut bytes = [0u8; 32];
    if fill_csprng(&mut bytes).is_err() {
        // 极端降级回退：仅当系统 CSPRNG 不可用时回退至多源混淆熵
        use std::collections::hash_map::RandomState;
        use std::hash::{BuildHasher, Hasher};
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        let pid = std::process::id() as u128;
        for chunk in bytes.chunks_mut(8) {
            let mut h = RandomState::new().build_hasher();
            h.write_u128(now ^ (pid << 32));
            chunk.copy_from_slice(&h.finish().to_le_bytes());
        }
    }
    let mut out = String::with_capacity(64);
    for b in bytes {
        out.push_str(&format!("{:02x}", b));
    }
    out
}

fn current_engine_token() -> &'static str {
    ENGINE_AUTH_TOKEN.get_or_init(generate_random_hex_32).as_str()
}

fn current_engine_nonce() -> &'static str {
    ENGINE_INSTANCE_NONCE
        .get_or_init(generate_random_hex_32)
        .as_str()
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

#[cfg(windows)]
fn assign_child_to_job_object(child: &Child) {
    use std::mem::size_of;
    use std::os::windows::io::AsRawHandle;
    use windows_sys::Win32::Foundation::{CloseHandle, HANDLE};
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
        SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };

    let job_raw = *ENGINE_JOB_HANDLE.get_or_init(|| unsafe {
        let job = CreateJobObjectW(std::ptr::null(), std::ptr::null());
        if job.is_null() {
            return 0;
        }
        let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        let ok = SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            (&info as *const JOBOBJECT_EXTENDED_LIMIT_INFORMATION).cast(),
            size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
        );
        if ok == 0 {
            CloseHandle(job);
            return 0;
        }
        job as usize
    });

    if job_raw != 0 {
        unsafe {
            let job: HANDLE = job_raw as HANDLE;
            let proc_handle: HANDLE = child.as_raw_handle().cast();
            if AssignProcessToJobObject(job, proc_handle) == 0 {
                log_debug("[job_object] AssignProcessToJobObject returned 0 (process may already be in nested job)");
            }
        }
    }
}

fn kill_engine_process() {
    if let Ok(mut lock) = LOCAL_ENGINE_PROCESS.lock() {
        if let Some(mut child) = lock.take() {
            // 先检查子进程是否已自然退出，避免对已复用 PID 误执行 taskkill
            match child.try_wait() {
                Ok(Some(status)) => {
                    log_debug(&format!(
                        "[kill_engine_process] child PID {} already exited ({})",
                        child.id(),
                        status
                    ));
                    return;
                }
                Ok(None) => {}
                Err(e) => {
                    log_debug(&format!("[kill_engine_process] try_wait failed: {}", e));
                }
            }

            let pid = child.id();
            log_debug(&format!(
                "[kill_engine_process] killing live engine process tree for PID {}",
                pid
            ));
            #[cfg(windows)]
            {
                use std::os::windows::process::CommandExt;
                const CREATE_NO_WINDOW: u32 = 0x08000000;
                // PyInstaller onefile 会派生子进程，仍需 /F /T 终止整棵树（叠加 Job Object 双保险）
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
    if cfg!(debug_assertions) {
        log_debug("[find_engine_binary] debug mode active: skipping static engine binaries to use live Python source code");
        return None;
    }

    let binary_name = if cfg!(windows) {
        "fairyreport-engine.exe"
    } else {
        "fairyreport-engine"
    };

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

fn rotate_if_large(path: &Path) {
    if let Ok(meta) = fs::metadata(path) {
        if meta.len() >= MAX_LOG_FILE_BYTES {
            let backup = path.with_extension("log.1");
            let _ = fs::remove_file(&backup);
            let _ = fs::rename(path, &backup);
        }
    }
}

fn log_debug(msg: &str) {
    if let Ok(dir) = state_dir() {
        let _ = fs::create_dir_all(&dir);
        let log_file = dir.join("fairyreport.log");
        rotate_if_large(&log_file);
        if let Ok(mut f) = fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(&log_file)
        {
            let ts = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map(|d| d.as_secs())
                .unwrap_or(0);
            let _ = writeln!(f, "[{}] {}", ts, msg);
        }
    }
}

fn open_engine_log_handles(data_dir: &Path) -> (Stdio, Stdio) {
    let _ = fs::create_dir_all(data_dir);
    let log_path = data_dir.join("engine-stderr.log");
    rotate_if_large(&log_path);
    match fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&log_path)
    {
        Ok(f_out) => match f_out.try_clone() {
            Ok(f_err) => (Stdio::from(f_out), Stdio::from(f_err)),
            Err(_) => (Stdio::from(f_out), Stdio::null()),
        },
        Err(_) => (Stdio::null(), Stdio::null()),
    }
}

/// 启动本地独立 Python 引擎（Job Object 托管 + 日志重定向 + 会话令牌/实例 Nonce）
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
    let (stdout_io, stderr_io) = open_engine_log_handles(&data_dir);
    let mut cmd = Command::new(&engine_bin);
    cmd.arg("--port")
        .arg(port.to_string())
        .env("ENGINE_DATA_DIR", &data_dir)
        .env("ENGINE_AUTH_TOKEN", current_engine_token())
        .env("ENGINE_INSTANCE_NONCE", current_engine_nonce())
        .stdout(stdout_io)
        .stderr(stderr_io);
    log_debug(&format!("[start_local_engine] using data_dir: {:?}", data_dir));

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x08000000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }

    match cmd.spawn() {
        Ok(child) => {
            #[cfg(windows)]
            assign_child_to_job_object(&child);
            log_debug(&format!(
                "[start_local_engine] spawned engine PID: {}",
                child.id()
            ));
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
        log_debug(&format!(
            "[start_dev_python_engine] requested on port {}",
            port
        ));
        kill_engine_process();
        let data_dir = state_dir()?;
        let (stdout_io, stderr_io) = open_engine_log_handles(&data_dir);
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
        .env("ENGINE_AUTH_TOKEN", current_engine_token())
        .env("ENGINE_INSTANCE_NONCE", current_engine_nonce())
        .stdout(stdout_io)
        .stderr(stderr_io);

        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x08000000;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        match cmd.spawn() {
            Ok(child) => {
                #[cfg(windows)]
                assign_child_to_job_object(&child);
                log_debug(&format!(
                    "[start_dev_python_engine] spawned PID: {}",
                    child.id()
                ));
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

/// 对本机指定端口执行原始 HTTP/1.1 `/health` 探测，完整读取全部响应字节（兼容 uvicorn 分包先发头、后发体）。
fn probe_health_http(port: u16, expected_nonce: Option<&str>) -> Result<bool, String> {
    use std::io::Read;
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

    let _ = stream.set_read_timeout(Some(Duration::from_millis(1500)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(1000)));
    let req = format!(
        "GET /health HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nConnection: close\r\n\r\n",
        port
    );
    if stream.write_all(req.as_bytes()).is_err() {
        return Ok(false);
    }

    // Connection: close 下读到 EOF（上限 16 KB），确保拿到 uvicorn 第二包发出的 JSON body
    let mut buf = Vec::with_capacity(1024);
    let _ = stream.take(16 * 1024).read_to_end(&mut buf);
    if buf.is_empty() {
        return Ok(false);
    }

    let resp = String::from_utf8_lossy(&buf);
    let status_ok = resp.contains("200 OK")
        && (resp.contains("\"status\":\"ok\"") || resp.contains("\"status\": \"ok\""));
    if !status_ok {
        return Ok(false);
    }
    if let Some(nonce) = expected_nonce {
        if !nonce.is_empty() && !resp.contains(nonce) {
            log_debug(&format!(
                "[check_engine_health] port {} /health nonce mismatch; ignoring foreign service",
                port
            ));
            return Ok(false);
        }
    }
    Ok(true)
}

/// 检查指定端口上的引擎是否健康就绪（检测托管子进程早退 + 校验 ENGINE_INSTANCE_NONCE 防端口抢占伪装）
#[tauri::command]
fn check_engine_health(port: u16) -> Result<bool, String> {
    // 1. 若有本宿主派生的托管子进程，先确认其未提前崩溃退出
    let has_managed_child = if let Ok(mut lock) = LOCAL_ENGINE_PROCESS.lock() {
        if let Some(child) = lock.as_mut() {
            match child.try_wait() {
                Ok(Some(exit_status)) => {
                    let msg = format!(
                        "本地计算引擎启动后提前退出（{}），请查看 data/engine-stderr.log 排查原因",
                        exit_status
                    );
                    log_debug(&format!("[check_engine_health] {}", msg));
                    *lock = None;
                    return Err(msg);
                }
                Ok(None) => true,
                Err(_) => true,
            }
        } else {
            false
        }
    } else {
        false
    };

    let expected_nonce = if has_managed_child {
        Some(current_engine_nonce())
    } else {
        None
    };
    let ok = probe_health_http(port, expected_nonce)?;
    if ok {
        log_debug(&format!(
            "[check_engine_health] port {} is ready (verified)",
            port
        ));
    }
    Ok(ok)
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
        Ok(repo.to_string_lossy().to_string())
    }
    #[cfg(not(debug_assertions))]
    {
        let exe = std::env::current_exe().map_err(|e| e.to_string())?;
        let dir = exe.parent().unwrap_or_else(|| Path::new("."));
        Ok(dir.to_string_lossy().to_string())
    }
}

fn write_file_atomically(path: &Path, content: &str) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let tmp_name = format!(
        ".{}.{}.tmp",
        path.file_name()
            .and_then(|n| n.to_str())
            .unwrap_or("state"),
        std::process::id()
    );
    let tmp_path = path.with_file_name(tmp_name);
    {
        let mut f = fs::File::create(&tmp_path).map_err(|e| e.to_string())?;
        f.write_all(content.as_bytes()).map_err(|e| e.to_string())?;
        f.sync_all().map_err(|e| e.to_string())?;
    }
    if let Err(e) = fs::rename(&tmp_path, path) {
        let _ = fs::remove_file(&tmp_path);
        return Err(e.to_string());
    }
    Ok(())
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

/// 原子写入持久化状态文件（临时文件 + fsync + 原子替换，防止断电/崩溃截断）。
#[tauri::command]
fn write_state(content: String) -> Result<(), String> {
    let path = state_path()?;
    write_file_atomically(&path, &content)
}

// ── 轻量零依赖 Base64 编解码（用于 Windows DPAPI 密文序列化）──
const B64_CHARS: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

fn base64_encode(input: &[u8]) -> String {
    let mut out = String::with_capacity(input.len().div_ceil(3) * 4);
    for chunk in input.chunks(3) {
        let b0 = chunk[0] as u32;
        let b1 = if chunk.len() > 1 { chunk[1] as u32 } else { 0 };
        let b2 = if chunk.len() > 2 { chunk[2] as u32 } else { 0 };
        let triple = (b0 << 16) | (b1 << 8) | b2;
        out.push(B64_CHARS[((triple >> 18) & 0x3f) as usize] as char);
        out.push(B64_CHARS[((triple >> 12) & 0x3f) as usize] as char);
        if chunk.len() > 1 {
            out.push(B64_CHARS[((triple >> 6) & 0x3f) as usize] as char);
        } else {
            out.push('=');
        }
        if chunk.len() > 2 {
            out.push(B64_CHARS[(triple & 0x3f) as usize] as char);
        } else {
            out.push('=');
        }
    }
    out
}

fn base64_decode(input: &str) -> Result<Vec<u8>, String> {
    let bytes: Vec<u8> = input
        .bytes()
        .filter(|b| !b.is_ascii_whitespace())
        .collect();
    if !bytes.len().is_multiple_of(4) {
        return Err("Base64 长度非法".to_string());
    }
    let val_of = |c: u8| -> Result<u8, String> {
        match c {
            b'A'..=b'Z' => Ok(c - b'A'),
            b'a'..=b'z' => Ok(c - b'a' + 26),
            b'0'..=b'9' => Ok(c - b'0' + 52),
            b'+' => Ok(62),
            b'/' => Ok(63),
            _ => Err("Base64 含非法字符".to_string()),
        }
    };
    let mut out = Vec::with_capacity(bytes.len() / 4 * 3);
    for chunk in bytes.chunks(4) {
        let a = val_of(chunk[0])? as u32;
        let b = val_of(chunk[1])? as u32;
        let pad2 = chunk[2] == b'=';
        let pad3 = chunk[3] == b'=';
        let c = if pad2 { 0 } else { val_of(chunk[2])? as u32 };
        let d = if pad3 { 0 } else { val_of(chunk[3])? as u32 };
        let triple = (a << 18) | (b << 12) | (c << 6) | d;
        out.push(((triple >> 16) & 0xff) as u8);
        if !pad2 {
            out.push(((triple >> 8) & 0xff) as u8);
        }
        if !pad3 {
            out.push((triple & 0xff) as u8);
        }
    }
    Ok(out)
}

/// 使用 Windows DPAPI (CryptProtectData) 加密敏感 API Key（当前登录用户上下文隔离，适用于安装版与便携版）。
#[tauri::command]
fn encrypt_secret(plaintext: String) -> Result<String, String> {
    if plaintext.is_empty() {
        return Ok(String::new());
    }
    #[cfg(windows)]
    {
        use windows_sys::Win32::Foundation::LocalFree;
        use windows_sys::Win32::Security::Cryptography::{
            CryptProtectData, CRYPTPROTECT_UI_FORBIDDEN, CRYPT_INTEGER_BLOB,
        };
        let raw = plaintext.as_bytes();
        let in_blob = CRYPT_INTEGER_BLOB {
            cbData: raw.len() as u32,
            pbData: raw.as_ptr() as *mut u8,
        };
        let mut out_blob = CRYPT_INTEGER_BLOB {
            cbData: 0,
            pbData: std::ptr::null_mut(),
        };
        let ok = unsafe {
            CryptProtectData(
                &in_blob,
                std::ptr::null(),
                std::ptr::null(),
                std::ptr::null_mut(),
                std::ptr::null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out_blob,
            )
        };
        if ok == 0 {
            return Err("Windows DPAPI 加密失败".to_string());
        }
        let cipher = unsafe {
            let slice = std::slice::from_raw_parts(out_blob.pbData, out_blob.cbData as usize);
            let vec = slice.to_vec();
            LocalFree(out_blob.pbData.cast());
            vec
        };
        Ok(format!("{}{}", DPAPI_PREFIX, base64_encode(&cipher)))
    }
    #[cfg(not(windows))]
    {
        Ok(plaintext)
    }
}

/// 使用 Windows DPAPI (CryptUnprotectData) 解密已加密的 API Key（跨机/跨账号无法解密时返回清晰中文重填引导）。
#[tauri::command]
fn decrypt_secret(ciphertext: String) -> Result<String, String> {
    if ciphertext.is_empty() {
        return Ok(String::new());
    }
    let Some(b64) = ciphertext.strip_prefix(DPAPI_PREFIX) else {
        // 兼容旧版明文配置：调用方读取后再次保存时自动升级为 DPAPI 密文
        return Ok(ciphertext);
    };
    #[cfg(windows)]
    {
        use windows_sys::Win32::Foundation::LocalFree;
        use windows_sys::Win32::Security::Cryptography::{
            CryptUnprotectData, CRYPTPROTECT_UI_FORBIDDEN, CRYPT_INTEGER_BLOB,
        };
        let cipher = base64_decode(b64).map_err(|_| {
            "本地密钥密文损坏，请在右上角「设置」中重新输入 API Key".to_string()
        })?;
        let in_blob = CRYPT_INTEGER_BLOB {
            cbData: cipher.len() as u32,
            pbData: cipher.as_ptr() as *mut u8,
        };
        let mut out_blob = CRYPT_INTEGER_BLOB {
            cbData: 0,
            pbData: std::ptr::null_mut(),
        };
        let ok = unsafe {
            CryptUnprotectData(
                &in_blob,
                std::ptr::null_mut(),
                std::ptr::null(),
                std::ptr::null_mut(),
                std::ptr::null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out_blob,
            )
        };
        if ok == 0 {
            return Err(
                "无法解密已保存的 API Key（便携包换机或切换 Windows 账号时需重新输入），请在右上角「设置」中重新配置"
                    .to_string(),
            );
        }
        let plain_bytes = unsafe {
            let slice = std::slice::from_raw_parts(out_blob.pbData, out_blob.cbData as usize);
            let vec = slice.to_vec();
            LocalFree(out_blob.pbData.cast());
            vec
        };
        String::from_utf8(plain_bytes)
            .map_err(|_| "解密后的密钥不是有效 UTF-8 文本，请重新输入 API Key".to_string())
    }
    #[cfg(not(windows))]
    {
        let _ = b64;
        Err("当前操作系统不支持解密 Windows DPAPI 密钥，请重新输入 API Key".to_string())
    }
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
    let mut guard = approved_paths()
        .lock()
        .map_err(|_| "路径白名单锁异常".to_string())?;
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
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.unminimize();
                let _ = window.set_focus();
            }
        }))
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_http::init())
        .plugin(tauri_plugin_dialog::init())
        .on_window_event(|_window, event| match event {
            tauri::WindowEvent::CloseRequested { .. } | tauri::WindowEvent::Destroyed => {
                kill_engine_process();
            }
            _ => {}
        })
        .invoke_handler(tauri::generate_handler![
            pick_free_port,
            engine_cwd,
            read_state,
            write_state,
            encrypt_secret,
            decrypt_secret,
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

    app.run(|_app_handle, event| match event {
        tauri::RunEvent::ExitRequested { .. } | tauri::RunEvent::Exit => {
            kill_engine_process();
        }
        _ => {}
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

    #[test]
    fn test_csprng_tokens_unique_and_64_hex() {
        let t1 = generate_random_hex_32();
        let t2 = generate_random_hex_32();
        assert_eq!(t1.len(), 64);
        assert_eq!(t2.len(), 64);
        assert_ne!(t1, t2);
        assert!(t1.chars().all(|c| c.is_ascii_hexdigit()));
    }

    #[test]
    fn test_base64_and_dpapi_roundtrip() {
        let sample = "sk-test-byok-secret-1234567890";
        let enc = encrypt_secret(sample.to_string()).expect("encrypt should succeed");
        #[cfg(windows)]
        assert!(enc.starts_with(DPAPI_PREFIX));
        let dec = decrypt_secret(enc).expect("decrypt should succeed");
        assert_eq!(dec, sample);

        // 明文旧配置兼容读取
        let legacy = decrypt_secret("sk-legacy-plain".to_string()).expect("legacy passthrough");
        assert_eq!(legacy, "sk-legacy-plain");

        // 篡改密文返回明确错误
        #[cfg(windows)]
        {
            let bad = decrypt_secret("dpapi:AAAA".to_string());
            assert!(bad.is_err());
        }
    }

    #[test]
    fn test_atomic_state_write_roundtrip() {
        let tmp = std::env::temp_dir().join(format!("fr_atomic_test_{}.json", std::process::id()));
        write_file_atomically(&tmp, "{\"ok\":1}").expect("atomic write 1");
        write_file_atomically(&tmp, "{\"ok\":2}").expect("atomic write 2");
        assert_eq!(fs::read_to_string(&tmp).unwrap(), "{\"ok\":2}");
        let _ = fs::remove_file(&tmp);
    }

    #[test]
    fn test_state_dir() {
        let dir = state_dir().expect("state_dir should succeed");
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

    #[test]
    fn test_probe_health_handles_split_tcp_packets_and_verifies_nonce() {
        use std::io::Read;
        use std::time::Duration;

        let listener = TcpListener::bind("127.0.0.1:0").expect("bind loopback");
        let port = listener.local_addr().unwrap().port();

        let server = std::thread::spawn(move || {
            for _ in 0..2 {
                if let Ok((mut conn, _)) = listener.accept() {
                    let mut req_buf = [0u8; 256];
                    let _ = conn.read(&mut req_buf);
                    // 模拟 uvicorn / h11 分包发送：第 1 包仅响应头，第 2 包发送 JSON body
                    let body = r#"{"status":"ok","host":"127.0.0.1","nonce":"nonce-split-ok"}"#;
                    let header = format!(
                        "HTTP/1.1 200 OK\r\ncontent-length: {}\r\ncontent-type: application/json\r\nconnection: close\r\n\r\n",
                        body.len()
                    );
                    let _ = conn.write_all(header.as_bytes());
                    let _ = conn.flush();
                    std::thread::sleep(Duration::from_millis(15));
                    let _ = conn.write_all(body.as_bytes());
                    let _ = conn.flush();
                }
            }
        });

        assert_eq!(probe_health_http(port, Some("nonce-split-ok")), Ok(true));
        assert_eq!(probe_health_http(port, Some("wrong-nonce")), Ok(false));
        server.join().expect("mock server thread finished");
    }
}
