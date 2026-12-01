"""
生成 FairyReport 100% 脱敏教学模拟演示样稿（.docx）及 Word 真实渲染对比图。

产出：
1. examples/demo_energy_storage_feasibility.docx — 基于真实 docx_builder.py 编译的出版级演示样稿
2. docs/images/before_after_docx.png — 左侧普通 AI 粘贴 Word 灾难 vs 右侧 Microsoft Word 真实渲染成品页对比图

运行方式：
    python scripts/build_demo_sample.py
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

from docx import Document
from docx.shared import Pt
from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from engine.app.export.docx_builder import build_merged_md, md_to_docx
from engine.app.writing.context_verifier import run_full_context_verification

DEMO_PROJ_NAME = "XX工业园区共享储能电站可研演示模拟项目"
DEMO_TITLE = "XX 工业园区 50MW/100MWh 共享储能电站可行性研究报告"
DEMO_SUBTITLE = "（开源功能演示模拟样稿 · 非真实项目文件）"
DEMO_AUTHOR_ORG = "XX 新能源科技有限公司（功能演示模拟主体）"
DEMO_REPORT_TYPE = "可行性研究报告"
DEMO_MATERIALS = [
    "XX园区共享储能模拟参数底稿.docx",
    "主设备模拟询价与投资测算表.xlsx",
    "储能技术路线模拟调研纪要.md",
]

DEMO_OUTLINE_CHAPTERS = [
    {"seq": 1, "title": "第一章 项目总论与建设背景", "level": 1},
    {"seq": 2, "title": "第二章 工程技术方案与设备选型", "level": 1},
    {"seq": 3, "title": "第三章 投资估算与财务模拟测算", "level": 1},
    {"seq": 4, "title": "第四章 风险识别与合规运营建议", "level": 1},
]

DEMO_OUTLINE_MD = """# 第一章 项目总论与建设背景
## 1.1 演示声明与项目基本概况
## 1.2 主要技术经济指标汇总（模拟测算）
## 1.3 园区电力负荷与共享储能需求分析
# 第二章 工程技术方案与设备选型
## 2.1 储能电池技术路线比选
## 2.2 系统电气一次架构与升压站设计
## 2.3 主要储能系统设备配置清单（模拟）
# 第三章 投资估算与财务模拟测算
## 3.1 工程总投资估算汇总（模拟）
## 3.2 资金筹措与教学模拟财务测算
# 第四章 风险识别与合规运营建议
## 4.1 关键技术、市场与安全风险评估
## 4.2 安全消防与并网合规保障措施
"""

CH1_CLEAN = """# 第一章 项目总论与建设背景

## 1.1 演示声明与项目基本概况

> **合规演示声明**：本文件由开源工具 FairyReport 基于公开技术标准模拟生成，所有建设主体、场地规模、设备清单与投资财务参数均为教学测试模拟数据，非真实工程项目批复文件，不构成任何投资建议。

随着工业园区分布式新能源渗透率持续提升，峰谷负荷差扩大与电网调峰压力加剧已成为制约园区绿电消纳的核心痛点。本项目拟在 XX 工业园区（模拟规划区位）建设一座装机规模为 50MW/100MWh 的电化学独立共享储能电站，建设单位为 XX 新能源科技有限公司（功能演示模拟主体）【源:XX园区共享储能模拟参数底稿.docx】。

项目规划用地面积为 25 亩，总建筑面积为 3,600 平方米，主要新建储能电池预制舱区、变流升压一体机区、35kV/110kV 升压站及综合控制楼。经模拟估算，项目总投资为 1.2 亿元，计划建设工期为 24 个月。电站建成后可通过参与电力现货峰谷套利、容量租赁及电网调频辅助服务，提升园区供电可靠性与新能源消纳能力【网:国家能源局《新型储能项目管理规范（暂行）》】。

## 1.2 主要技术经济指标汇总（模拟测算）

为便于前后章节指标交叉核对，本项目基准模拟方案的核心工程技术与经济指标汇总见下表【源:主设备模拟询价与投资测算表.xlsx】。

**表 1-1 项目主要技术经济指标汇总表（教学模拟参数，非真实项目）**

| 序号 | 指标名称 | 单位 | 模拟基准数值 | 备注说明 |
| :---: | :--- | :---: | :---: | :--- |
| 1 | 储能电站额定装机规模 | MW/MWh | 50 / 100 | 2 小时磷酸铁锂储能系统 |
| 2 | 规划净用地面积 | 亩 | 25.00 | 约合 1.67 公顷（模拟场地） |
| 3 | 总建筑面积 | ㎡ | 3,600 | 含中控楼、配电室及消防泵房 |
| 4 | 项目估算总投资 | 万元 | 12,000 | 约合 1.20 亿元（含预备费） |
| 5 | 计划建设工期 | 个月 | 24 | 分土建、设备安装与并网调试阶段 |
| 6 | 达产年营业收入（模拟） | 万元/年 | 2,680 | 峰谷套利 + 容量租赁模拟测算 |
| 7 | 项目投资财务内部收益率（FIRR） | % | 9.85 | 所得税后基准教学模拟值 |
| 8 | 资本金财务内部收益率 | % | 12.40 | 资本金比例按 30% 模拟测算 |

## 1.3 园区电力负荷与共享储能需求分析

在现有分时电价机制下，工业园区白天光伏大发时段存在一定程度的低谷富余电力，而晚间生产高峰时段尖峰电价突出。通过建设独立共享储能电站，园区内新能源场站可通过容量租赁方式满足配置要求，避免分散自建导致的利用率偏低与运维成本高企问题【网:工业和信息化部等部门《关于推动能源电子产业发展的指导意见》】。

依据《电化学储能电站设计规范》要求，电站选址需充分避开居民密集区与地质灾害隐患区，并满足消防车道环形布置及安全防火间距约束【网:国家标准《电化学储能电站设计规范》GB 51048】。本模拟方案依托园区变电站周边预留工业用地，具备就近 110kV 接入条件，可显著缩短送出线路投资与线损。"""

CH2_CLEAN = """# 第二章 工程技术方案与设备选型

## 2.1 储能电池技术路线比选

电化学储能电站的本体选型直接决定电站全生命周期度电成本（LCOS）、转换效率与本质安全水平。结合 2 小时中短时调峰与共享容量租赁的运行特征，本章节对磷酸铁锂（LFP）电池与全钒液流（VFB）电池两类成熟技术路线开展多维比选【源:储能技术路线模拟调研纪要.md】。

**表 2-1 主流电化学储能电池技术路线综合比选表（教学模拟参数）**

| 比较维度 | 方案一：磷酸铁锂电池（推荐） | 方案二：全钒液流电池 | 比选结论 |
| :--- | :--- | :--- | :--- |
| 系统直流侧循环寿命 | ≥ 8,000 次（0.5C 充放） | ≥ 15,000 次 | 液流电池寿命占优 |
| 系统综合转换效率 | 86% ~ 88% | 68% ~ 72% | 磷酸铁锂效率明显更高 |
| 单位能量初投资（模拟） | 约 1.05 元/Wh | 约 2.60 元/Wh | 磷酸铁锂经济性优势突出 |
| 占地面积需求（50MW/100MWh） | 约 25 亩（1.67 公顷） | 约 48 亩（3.20 公顷） | 园区场地紧张，LFP 更适配 |
| 热失控与安全防控 | 液冷温控 + Pack 级全氟己酮消防 | 水系电解液本质不燃 | 需配置多级主动安全预警 |

综合考虑本项目规划用地面积为 1.67 公顷（折合 25 亩）、总建筑面积为 3,600 平方米的场地条件及 2 小时充放电时长定位，模拟推荐采用 **磷酸铁锂液冷储能系统**，通过电芯级温度监控、可燃气体探测及自动灭火联动系统确保电站安全稳定运行【网:国家标准《电化学储能系统接入电网技术规定》GB/T 36547】。

## 2.2 系统电气一次架构与升压站设计

本项目 50MW/100MWh 储能系统拟划分为 20 套 2.5MW/5.0MWh 储能单元，每套单元配置 1 台 5MWh 液冷电池预制舱及 1 台 2.5MW 变流升压一体机，经 35kV 集电线路汇流至新建 110kV 升压站，再通过 1 回 110kV 线路接入园区变电站【源:XX园区共享储能模拟参数底稿.docx】。

电站同步建设能量管理系统（EMS）、电池管理系统（BMS）与一次调频快速响应装置，满足涉网有功/无功调节、高/低电压穿越及黑启动辅助要求，全站自动化监控系统采用纯本地双机冗余部署。

## 2.3 主要储能系统设备配置清单（模拟）

**表 2-2 50MW/100MWh 共享储能电站主要工艺设备清单（教学模拟参数）**

| 序号 | 设备名称 | 规格型号（模拟） | 数量 | 单位 | 备注 |
| :---: | :--- | :--- | :---: | :---: | :--- |
| 1 | 液冷磷酸铁锂电池预制舱 | 5.015MWh / 1500V | 20 | 套 | 含 BMS 与 Pack 级消防 |
| 2 | 变流升压一体机（PCS） | 2.5MW / 35kV 干变 | 20 | 台 | 支持构网型控制功能 |
| 3 | 110kV 主变压器 | 63MVA / 110±8×1.25%/35kV | 1 | 台 | 油浸式低损耗主变 |
| 4 | 35kV 开关柜及无功补偿 | SVG ±10Mvar + 铠装柜 | 1 | 批 | 满足并网电能质量规范 |
| 5 | 站级能量管理系统（EMS） | 本地双机热备 + 功率预测 | 1 | 套 | 接入园区微网调度接口 |"""

CH3_CLEAN = """# 第三章 投资估算与财务模拟测算

## 3.1 工程总投资估算汇总（模拟）

本项目投资估算参照现行电力工程建设预算编制规定及设备模拟询价结果测算【源:主设备模拟询价与投资测算表.xlsx】。经汇总，项目估算总投资为 12,000 万元（折合 1.2 亿元），单位千瓦时静态投资约为 1,200 元/kWh，项目建设工期为 24 个月。各分项投资构成见下表。

**表 3-1 项目总投资估算汇总表（教学模拟参数，非真实项目）**

| 序号 | 工程或费用名称 | 模拟估算金额（万元） | 占总投资比例（%） | 测算说明 |
| :---: | :--- | :---: | :---: | :--- |
| 1 | 储能电池及 PCS 主设备购置费 | 7,800 | 65.00 | 20 套 5MWh 液冷电池舱及变流升压机 |
| 2 | 升压站电气及送出接入工程 | 1,680 | 14.00 | 110kV 主变、开关站及外线模拟估算 |
| 3 | 土建基础、综合楼及消防工程 | 1,020 | 8.50 | 总建筑面积 3,600 平方米及消防水池 |
| 4 | 工程建设其他费用及土地费用 | 840 | 7.00 | 含勘察设计、监理及 25 亩用地模拟费 |
| 5 | 基本预备费及建设期利息 | 660 | 5.50 | 按静态投资 5% 及建设期贷款模拟 |
| **合计** | **项目总投资估算** | **12,000** | **100.00** | **与总论章节 1.2 亿元口径完全一致** |

## 3.2 资金筹措与教学模拟财务测算

本项目模拟采用“30% 企业自有资本金 + 70% 长期银行贷款”的融资结构，其中资本金 3,600 万元，银行贷款 8,400 万元（贷款利率按 3.85%、还款期 12 年模拟）。运营期按 15 年测算，系统年均等效充放电循环按 330 次、综合转换效率 87% 模拟，达产年营业收入为 2,680 万元（含峰谷价差收益与容量租赁模拟收入）【源:主设备模拟询价与投资测算表.xlsx】。

**表 3-2 项目模拟财务评价核心指标汇总表（教学模拟参数，不构成投资建议）**

| 序号 | 财务评价指标名称 | 单位 | 模拟测算结果 | 基准参考说明 |
| :---: | :--- | :---: | :---: | :--- |
| 1 | 达产年营业收入 | 万元/年 | 2,680 | 基准情景模拟收入 |
| 2 | 年均总成本费用（含折旧运维） | 万元/年 | 1,420 | 含第 10 年电芯局部补容预提 |
| 3 | 项目投资财务内部收益率（所得税后） | % | 9.85 | 高于 8.0% 行业基准收益率 |
| 4 | 项目资本金财务内部收益率 | % | 12.40 | 财务盈利能力模拟达标 |
| 5 | 投资回收期（所得税后，含建设期） | 年 | 8.6 | 静态回收周期处于合理区间 |

在基准情景下，项目投资财务内部收益率为 9.85%，资本金财务内部收益率为 12.40%，具备较好的教学模拟经济可行性。若进入敏感性分析情景，当峰谷价差下调 15% 时，达产年营业收入降至 2,278 万元，提示运营期需重点通过签署长期容量租赁协议锁定基础现金流。"""

# 冲突演示版本：在第三章刻意植入 2 处典型前后打架（总投资 10,500 万元 vs 1.2 亿元；建设工期 3 年 vs 24 个月）
CH3_CONFLICT = (
    CH3_CLEAN.replace("项目估算总投资为 12,000 万元（折合 1.2 亿元）", "项目估算总投资为 10,500 万元")
    .replace("项目建设工期为 24 个月", "项目建设工期为 3 年")
    .replace("| **合计** | **项目总投资估算** | **12,000** | **100.00** | **与总论章节 1.2 亿元口径完全一致** |",
             "| **合计** | **项目总投资估算** | **10,500** | **100.00** | **与第一章 1.2 亿元存在 1,500 万元口径差异** |")
)

CH4_CLEAN = """# 第四章 风险识别与合规运营建议

## 4.1 关键技术、市场与安全风险评估

电化学储能电站在全生命周期内面临消防热失控、现货电价波动及电池容量衰减等主要风险。本模拟方案针对关键风险因子构建定性定量评估矩阵，并逐项明确工程与管理缓释举措【网:国家标准《电化学储能电站安全规程》GB/T 42288】。

**表 4-1 项目主要风险识别与应对矩阵（教学模拟）**

| 风险类别 | 关键风险描述 | 风险等级 | 针对性工程与管理缓释措施 |
| :--- | :--- | :---: | :--- |
| 本质安全风险 | 锂电池局部过充或热失控引发舱体蔓延 | 高 | 采用液冷温控、防爆泄压板及 Pack 级早期探测自动灭火 |
| 市场收益风险 | 园区峰谷电价机制调整导致价差收窄 | 中 | 通过中长期容量租赁协议锁定 50% 以上基础收入 |
| 运维衰减风险 | 高频充放电导致电芯循环容量衰减超预期 | 中 | 合同约定设备质保衰减红线，预留第 10 年补容改造资金 |
| 并网合规风险 | 涉网测试未通过导致延期投产 | 低 | 前置开展电网接入系统评审与仿真建模测试 |

## 4.2 安全消防与并网合规保障措施

项目全过程应严格执行电化学储能电站消防设计审查与竣工验收制度，电池预制舱之间防火间距满足《电化学储能电站安全规程》要求，站内配备独立消防水池、火灾自动报警系统及事故应急演练预案【网:国家标准《电化学储能电站安全规程》GB/T 42288】。同时建议依托纯本地化文档与数据留痕机制，妥善管理设备询价、勘察设计与并网试验等商业敏感底稿，确保项目各阶段技术经济口径前后一致、有据可查。"""

DEMO_CLEAN_CHAPTERS = {
    "1": CH1_CLEAN,
    "2": CH2_CLEAN,
    "3": CH3_CLEAN,
    "4": CH4_CLEAN,
}

DEMO_CONFLICT_CHAPTERS = {
    "1": CH1_CLEAN,
    "2": CH2_CLEAN,
    "3": CH3_CONFLICT,
    "4": CH4_CLEAN,
}

DEMO_OUTLINE_DATA = {
    "report_type": DEMO_REPORT_TYPE,
    "outline_md": DEMO_OUTLINE_MD,
    "chapters": DEMO_OUTLINE_CHAPTERS,
    "writing_order": [2, 3, 4, 1],
    "writing_order_reason": "推荐先写工程技术方案、投资估算与风险分析等主体章节，最后汇总生成第一章总论与主要技术经济指标表，从源头降低前后数据打架概率。",
    "updated_at": "2026-12-01T10:00:00",
}

DEMO_REVIEWS_DATA = {
    "reviews": {
        "3": {
            "overall_score": 78,
            "dimension_scores": {
                "完整性": 94,
                "一致性": 62,
                "合规性": 96,
                "数据充分性": 91,
            },
            "issues": [
                {
                    "category": "跨章数值冲突",
                    "severity": "critical",
                    "description": "本章正文与表 3-1 估算总投资为 10,500 万元，与第一章《总论》表述的“项目总投资为 1.2 亿元（12,000 万元）”存在 1,500 万元（12.5%）差异。",
                    "suggestion": "请核对主设备询价底稿，将本章估算总投资统一修正为 12,000 万元（1.2 亿元），或同步修订第一章总论与表 1-1。",
                },
                {
                    "category": "跨章数值冲突",
                    "severity": "major",
                    "description": "本章载明“建设工期为 3 年（36 个月）”，与第一章《总论》及表 1-1 的“建设工期为 24 个月”不一致。",
                    "suggestion": "请统一建设工期口径为 24 个月（2 年），并核对建设期利息测算年限。",
                },
                {
                    "category": "数据充分性",
                    "severity": "info",
                    "description": "财务测算表已列出基准情景收益率，建议在注脚明确说明不含电网侧辅助服务补贴的保守边界。",
                    "suggestion": "在表 3-2 备注栏补充说明模拟边界条件。",
                },
            ],
            "numerical_checks": [
                {
                    "indicator": "项目总投资",
                    "draft_value": "10,500 万元",
                    "source_value": "1.2 亿元（12,000 万元）",
                    "consistent": False,
                    "detail": "跨单位自动换算后存在 1,500 万元（12.5%）口径偏差",
                },
                {
                    "indicator": "建设工期",
                    "draft_value": "3 年（36 个月）",
                    "source_value": "24 个月",
                    "consistent": False,
                    "detail": "年/月自动换算后存在 12 个月偏差",
                },
                {
                    "indicator": "规划用地面积",
                    "draft_value": "25 亩",
                    "source_value": "1.67 公顷（25.05 亩）",
                    "consistent": True,
                    "detail": "公顷/亩自动换算吻合",
                },
            ],
            "data_gaps": [
                {
                    "item": "电网侧辅助服务收益边界说明",
                    "description": "建议在表 3-2 备注栏补充说明模拟边界不含电网侧临时调峰补贴。",
                }
            ],
            "summary": "发现 2 项跨章节核心经济技术指标口径冲突（总投资与建设工期），建议完成单项局部修复销号后再执行出版级 Word 导出。",
            "status": "reviewed",
        }
    },
    "updated_at": "2026-12-01T10:05:00",
}


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = (
        ["C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/simhei.ttf"]
        if bold
        else ["C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simsun.ttc"]
    )
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def _create_ugly_before_docx(path: Path) -> None:
    """构造一份典型的『通用网页 AI 直接复制粘贴进 Word』反面教材（无封面、标题正文粘连、原始管道符乱表、引用未编号）。"""
    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10.5)

    lines = [
        "# 第一章 项目总论与建设背景",
        "## 1.1 项目概况一、项目背景近年来随着工业园区新能源装机增长，项目拟建设 50MW/100MWh 共享储能电站，总投资约 1.2 亿元，建设工期 24 个月。数据参考来源：某行业网站、公开资料（无具体出处与标准号）。",
        "### 主要技术经济指标表（Markdown 粘贴变形）",
        "| 序号 | 指标名称 | 数值 | 单位 |",
        "| --- | --- | --- | --- |",
        "| 1 | 装机规模 | 50/100 | MW/MWh |",
        "| 2 | 估算总投资 | 1.2 | 亿元 |",
        "| 3 | 建设工期 | 24 | 个月 |",
        "| 4 | 财务内部收益率 | 9.85% | % |",
        "",
        "## 3.1 投资估算与资金筹措（前后数字已打架，人工难发现）",
        "经过初步测算本项目估算总投资为 10,500 万元（注意：与第一章 1.2 亿元相差 1,500 万元！），预计建设期为 3 年（与第一章 24 个月冲突！）。设备购置费占比 65%，其余为土建与预备费。",
        "参考文献：[待补充] 国家能源局某通知；[待补充] 储能设计规范（编号缺失、未按 GB/T 7714 排序）。",
    ]
    for line in lines:
        p = doc.add_paragraph(line)
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(2)

    # 再加一个 Word 默认黑框无层次丑表格，模拟粘贴表格后的常见惨状
    t = doc.add_table(rows=4, cols=4)
    t.style = "Table Grid"
    rows = [
        ["指标", "第一章写法", "第七章写法", "问题"],
        ["总投资", "1.2 亿元", "10,500 万元", "前后差 1,500 万"],
        ["建设工期", "24 个月", "3 年", "前后差 12 个月"],
        ["表格样式", "全黑网格线", "无三线表规范", "需手工逐表重画"],
    ]
    for r_idx, row in enumerate(rows):
        for c_idx, val in enumerate(row):
            t.cell(r_idx, c_idx).text = val

    doc.save(str(path))


def _docx_to_page_images(docx_path: Path, max_pages: int = 8, dpi: int = 150) -> list[Image.Image]:
    """调用本机 Microsoft Word COM 将真实 .docx 转 PDF，再用 PyMuPDF 渲染高清页面图。"""
    import fitz
    import win32com.client

    with tempfile.TemporaryDirectory() as tmp:
        pdf_path = Path(tmp) / "out.pdf"
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        try:
            doc = word.Documents.Open(str(docx_path.resolve()), ReadOnly=True)
            doc.SaveAs(str(pdf_path.resolve()), FileFormat=17)  # 17 = wdFormatPDF
            doc.Close(False)
        finally:
            word.Quit()

        pdf = fitz.open(str(pdf_path))
        imgs: list[Image.Image] = []
        try:
            for idx in range(min(len(pdf), max_pages)):
                pix = pdf[idx].get_pixmap(dpi=dpi)
                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                imgs.append(img)
        finally:
            pdf.close()
        return imgs


def _find_best_table_page_index(docx_path: Path, total_pages: int) -> int:
    """定位包含『表 1-1』三线表的真实页码索引。"""
    import fitz
    import win32com.client

    with tempfile.TemporaryDirectory() as tmp:
        pdf_path = Path(tmp) / "probe.pdf"
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        try:
            doc = word.Documents.Open(str(docx_path.resolve()), ReadOnly=True)
            doc.SaveAs(str(pdf_path.resolve()), FileFormat=17)
            doc.Close(False)
        finally:
            word.Quit()

        pdf = fitz.open(str(pdf_path))
        try:
            for i, page in enumerate(pdf):
                txt = page.get_text("text")
                if "主要技术经济指标" in txt and "12,000" in txt:
                    return i
        finally:
            pdf.close()
    return min(2, max(0, total_pages - 1))


def build_before_after_image(clean_docx: Path, output_png: Path) -> None:
    """合成真实 Microsoft Word 渲染的左右对比图（左：普通粘贴灾难；右：FairyReport 真实封面+三线表页）。"""
    with tempfile.TemporaryDirectory() as tmp:
        ugly_docx = Path(tmp) / "ugly_before.docx"
        _create_ugly_before_docx(ugly_docx)

        before_pages = _docx_to_page_images(ugly_docx, max_pages=1, dpi=140)
        after_pages = _docx_to_page_images(clean_docx, max_pages=10, dpi=140)

    if not before_pages or not after_pages:
        raise RuntimeError("Word 渲染页面失败，无法生成对比图")

    # 挑选：左图 = 粘贴乱码页；右图1 = 正式封面页（第 0 页）；右图2 = 含标准三线表的正文页
    table_idx = 2 if len(after_pages) > 2 else len(after_pages) - 1
    # 更精准定位包含三线表的正文页
    import fitz
    import win32com.client
    with tempfile.TemporaryDirectory() as tmp:
        pdf_path = Path(tmp) / "scan.pdf"
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        try:
            doc = word.Documents.Open(str(clean_docx.resolve()), ReadOnly=True)
            doc.SaveAs(str(pdf_path.resolve()), FileFormat=17)
            doc.Close(False)
        finally:
            word.Quit()
        pdf = fitz.open(str(pdf_path))
        try:
            for i, page in enumerate(pdf):
                txt = page.get_text("text")
                if "表 1-1" in txt or "主要技术经济指标汇总表" in txt:
                    table_idx = i
                    break
        finally:
            pdf.close()

    before_img = before_pages[0]
    cover_img = after_pages[0]
    table_img = after_pages[min(table_idx, len(after_pages) - 1)]

    # 统一高度缩放
    canvas_w, canvas_h = 1920, 1080
    bg = Image.new("RGB", (canvas_w, canvas_h), (248, 250, 252))
    draw = ImageDraw.Draw(bg)

    # 顶部深色对比标题栏
    draw.rectangle([0, 0, canvas_w, 102], fill=(15, 23, 42))
    f_title = _load_font(34, bold=True)
    f_sub = _load_font(20, bold=False)
    f_badge = _load_font(22, bold=True)
    f_foot = _load_font(17, bold=False)

    draw.text((48, 18), "Word 成品排版真实对比：通用聊天复制粘贴  VS  FairyReport 一键编译导出", fill=(255, 255, 255), font=f_title)
    draw.text((48, 64), "右侧均为本仓库 examples/demo_energy_storage_feasibility.docx 在 Microsoft Word 中的真实渲染页（非概念效果图）", fill=(148, 163, 184), font=f_sub)

    # 左右分栏卡片背景
    # 左栏（Before）
    draw.rounded_rectangle([32, 124, 648, 1016], radius=16, fill=(255, 241, 242), outline=(251, 113, 133), width=2)
    draw.rounded_rectangle([50, 140, 630, 186], radius=8, fill=(225, 29, 72))
    draw.text((68, 149), "[痛点对比] 通用网页 AI 直接复制进 Word", fill=(255, 255, 255), font=f_badge)

    # 右栏（After）
    draw.rounded_rectangle([676, 124, 1888, 1016], radius=16, fill=(236, 253, 245), outline=(16, 185, 129), width=2)
    draw.rounded_rectangle([694, 140, 1870, 186], radius=8, fill=(5, 150, 105))
    draw.text((712, 149), "[一键成品] FairyReport 导出 .docx（正式封面 + 标准三线表 + 跨章对账 + GB/T 7714 参考文献）", fill=(255, 255, 255), font=f_badge)

    def paste_page(img: Image.Image, x: int, y: int, target_h: int, max_w: int) -> tuple[int, int]:
        scale = min(target_h / img.height, max_w / img.width)
        tw, th = int(img.width * scale), int(img.height * scale)
        resized = img.resize((tw, th), Image.Resampling.LANCZOS)
        # 投影阴影
        draw.rectangle([x + 6, y + 6, x + tw + 6, y + th + 6], fill=(203, 213, 225))
        bg.paste(resized, (x, y))
        draw.rectangle([x, y, x + tw, y + th], outline=(148, 163, 184), width=1)
        return tw, th

    page_h = 786
    # 左栏居中贴入（限制最大宽度不越框）
    bw, _ = paste_page(before_img, 58, 206, page_h, max_w=564)
    # 右栏双页并排（封面 + 标准三线表正文页）
    w1, _ = paste_page(cover_img, 706, 206, page_h, max_w=566)
    paste_page(table_img, 706 + w1 + 26, 206, page_h, max_w=566)

    # 底部合规声明栏
    draw.rectangle([0, 1032, canvas_w, canvas_h], fill=(241, 245, 249))
    draw.text(
        (48, 1044),
        "【开源功能演示模拟样稿】所有建设主体与投资财务参数均为教学测试模拟数据，非真实项目批复文件，不构成任何投资建议。",
        fill=(71, 85, 105),
        font=f_foot,
    )

    output_png.parent.mkdir(parents=True, exist_ok=True)
    bg.save(str(output_png), optimize=True)
    print(f"[OK] Generated real Word comparison graphic: {output_png} ({output_png.stat().st_size // 1024} KB)")


def main() -> None:
    # 1. 验证干净版 0 冲突
    clean_verify = run_full_context_verification(
        DEMO_CLEAN_CHAPTERS,
        project=DEMO_PROJ_NAME,
        report_type=DEMO_REPORT_TYPE,
        project_materials=DEMO_MATERIALS,
    )
    print(f"[CHECK] Clean demo verify: score={clean_verify.score}, conflicts={clean_verify.conflicts_count}, warnings={clean_verify.warnings_count}, passed={clean_verify.passed_count}")
    assert clean_verify.conflicts_count == 0, f"Clean demo should have 0 conflicts, got {clean_verify.conflicts_count}"

    # 2. 验证冲突版真实抓出 2 处跨章数值打架
    conflict_verify = run_full_context_verification(
        DEMO_CONFLICT_CHAPTERS,
        project=DEMO_PROJ_NAME,
        report_type=DEMO_REPORT_TYPE,
        project_materials=DEMO_MATERIALS,
    )
    print(f"[CHECK] Conflict demo verify: score={conflict_verify.score}, conflicts={conflict_verify.conflicts_count}")
    for item in conflict_verify.items:
        if item.status == "conflict":
            print(f"   -> Caught conflict: {item.title} | {item.description[:80]}")
    assert conflict_verify.conflicts_count >= 2, f"Expected >=2 conflicts, got {conflict_verify.conflicts_count}"

    # 3. 导出合规 .docx 样稿到 examples/
    examples_dir = REPO_ROOT / "examples"
    examples_dir.mkdir(parents=True, exist_ok=True)
    out_docx = examples_dir / "demo_energy_storage_feasibility.docx"

    merged_md = build_merged_md(
        chapters=DEMO_CLEAN_CHAPTERS,
        include_refs=True,
    )
    md_to_docx(
        md_content=merged_md,
        output_path=str(out_docx),
        title=DEMO_TITLE,
        subtitle=DEMO_SUBTITLE,
        skeleton=DEMO_OUTLINE_MD,
        report_type=DEMO_REPORT_TYPE,
        author_org=DEMO_AUTHOR_ORG,
        qualification="开源演示模拟样本（教学测算，非正式批复）",
        date_str="2026年12月（模拟演示）",
    )
    print(f"[OK] Exported compliant sample DOCX: {out_docx} ({out_docx.stat().st_size // 1024} KB)")

    # 4. 用真实 Microsoft Word 渲染 Before/After 对比图
    out_png = REPO_ROOT / "docs" / "images" / "before_after_docx.png"
    build_before_after_image(out_docx, out_png)


if __name__ == "__main__":
    main()
