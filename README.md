# Voice Flow CN Studio

专为 **Windows 中文语音输入 +「给 AI 提需求」** 打造的开源桌面声学工作台。集 **本地离线极速识别、云端高精 ASR 一键切换、多厂商 API 排版中心、内置声学试说台、实时响应速度趋势图与悬浮波形胶囊** 于一体。

---

## 核心特性

- **极简浅色建筑感工作台**：珠光浅灰侧栏 + 纯白宽裕画布 + 统一黑曜石矢量图标体系 + `Noto Sans SC` / `DIN Next LT Pro` 精细中英文混排。双击启动即见主工作台，关闭窗口自动收进右下角系统托盘待机。
- **内置「声学试说台」与响应趋势图**：在首页直接点击 **「开始试说」** 即可查看实时 32 柱动态声波、原稿 vs 排版结果对照、毫秒级比例拆分条以及最近 16 句的堆叠响应速度趋势图（支持鼠标悬停查看逐句耗时明细）。
- **双模式语音识别（ASR）**：
  - **本地离线免费**：`sherpa-onnx` + 阿里开源 `SenseVoiceSmall (INT8)` + `Silero VAD` + 首尾静音自动裁剪（短句约 0.1~0.2s）。
  - **云端高精一键预设**：内置 **硅基流动（`TeleAI/TeleSpeechASR` / `SenseVoiceSmall`）**、**Groq（`whisper-large-v3-turbo`）**、**OpenAI Audio** 及自定义 OpenAI 兼容语音接口，断网/超时自动回退本地。
- **多厂商一键 API 排版中心**：
  - 预置 **本地 Ollama（`qwen2.5:3b` / `1.5b`）**、**DeepSeek（`deepseek-chat` / `deepseek-flash`）**、**智谱 BigModel（`glm-4-flash`）**、**硅基流动**、**阿里云百炼 DashScope**、**Kimi / Moonshot**、**极速离线规则** 与自定义 OpenAI 兼容接口。
  - 各厂商独立保存 API Key 互不覆盖；内置 **KV-Cache 固定前缀保护**、本地 `num_ctx=1024` 匹配预热、超短句（≤4 字）直出与 **上下文同音错字纠偏**。
- **丝滑桌面全局语音输入**：
  - 默认按住 **`Ctrl + 空格键`（`Ctrl + Space`）** 说话，松手自动排版并无损粘贴到当前光标处（底层钩子自动拦截空格，不误切系统输入法）。
  - 长段口述时按住 `Ctrl + Space` 轻按一下 **`Tab`** 即可锁麦免按住，说完再按 `Ctrl + Space` 上屏或按 `Esc` 取消。
  - 支持个人热词表、固定错词替换与拼音同音替换，首页与历史记录均支持 **「+ 纠错入库」**。

---

## 快速安装与运行（Windows）

### 环境要求
- Windows 10 / 11，Python 3.11+
- （可选）本地离线排版需安装 [Ollama](https://ollama.com/) 并拉取 `qwen2.5:3b`；也可直接粘贴 DeepSeek / 智谱 / 硅基流动等云端 API Key 零显存运行。

### 安装步骤
```powershell
git clone https://github.com/xuy031045-maker/voice-flow-cn.git
cd voice-flow-cn
python -m venv .venv
.\.venv\Scripts\pip install -e .
```

### 启动方式
- 直接双击 [启动语音工具.bat](./启动语音工具.bat)（首次运行将自动引导下载本地 SenseVoiceSmall + Silero VAD 离线模型至 `models/` 目录）。
- 或命令行启动：
  ```powershell
  .\.venv\Scripts\python.exe -X utf8 -m voice_flow.main
  ```

---

## 排查、自检与测试

- 环境与模型诊断：双击 [诊断与模型检查.bat](./诊断与模型检查.bat) 或运行 `python -m voice_flow.main --check`
- 运行自动化测试套件：
  ```powershell
  .\.venv\Scripts\python.exe -X utf8 -m pytest tests/ -v
  ```
- 运行日志位于 `data/logs/voice_flow.log`（所有本地配置、API Key、语音历史均仅保存在本机 `data/` 目录，已被 `.gitignore` 严格排除）。
