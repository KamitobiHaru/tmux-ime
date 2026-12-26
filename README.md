# tmux-ime

`tmux-ime` 是运行在 tmux 状态栏里的离线中文拼音输入法：拼音和候选显示在窗口标签上方的两行，按数字、空格或方向键把汉字写回当前窗格；不组字时按键透传给终端。适用于普通 Linux 终端和 SSH 里的 tmux，不需要图形界面、系统输入法框架或网络。

解码内核使用 **librime**（Rime 输入法引擎），**整句优先、前缀/补全候选随后**；一个常驻守护进程负责状态、Rime 会话和渲染，按键不经过新进程启动。

仓库名为 `tmux-ime`；内部运行时使用的名称是 `tmux-pinyin-bar`（Unix socket、Rime 用户数据目录等）。

## 特性

- librime 整句解码：`kanyixiazhegemulu` 首选「看一下这个目录」，随后给出「看一下」等前缀候选；选中前缀后剩余拼音留在缓冲里继续组词。
- 拼音行按当前高亮候选显示音节空格（如 `xian` 高亮「西安」显示 `xi an`、高亮「先」显示 `xian`）；左右方向键可逐字移入拼音中间修改，光标右侧字母反色标出。
- 中文态标点输出全角符号：`! $ ^ ( ) _ \ [ ] ; : " ' , < . > ?`，双引号和单引号成对交替（`'` 在组字时仍是音节分隔符）。
- 低延迟：按键经 Unix socket 发给常驻 daemon，本机 x86_64 实测中位约 6–7 ms/键，空缓冲透传约 5 ms。
- 三行底栏：上两行是拼音与候选，最底行保留你原有的 tmux 窗口标签；状态栏始终固定 3 行，窗格不跳动。
- 全程离线：词库和 OpenCC 数据都在仓库里，用户选词只写入本机 Rime userdb。
- 不吞键：空缓冲时的回车、空格、数字、上下左右方向键、翻页键、Esc 和退格都原样透传；英文态全部按键透传。

## 环境要求

- Linux（目前在 x86_64 验证；ARM Linux / macOS 尚未验证，见「移植到其他平台」）
- tmux ≥ 3.3
- Python 3（仅使用标准库）
- librime 运行库
- C 编译器（`cc` / `clang`，首次加载时自动编译 C shim 和 Unix socket 客户端）

Ubuntu / Debian 安装依赖：

```sh
sudo apt install tmux python3 librime1t64 build-essential
```

如果发行版没有 `librime1t64` 这个包名，可安装对应的 librime 运行库或 `librime-dev`（包含运行时）。`native/rime_api.h` 已随仓库提供，编译 shim 不依赖系统开发头文件。

macOS 依赖（未验证）：

```sh
brew install tmux python librime
xcode-select --install
```

## 安装

把仓库克隆到固定目录（例如 `~/.config/tmux-pinyin-bar`）：

```sh
git clone git@github.com:KamitobiHaru/tmux-ime.git ~/.config/tmux-pinyin-bar
# 或：git clone https://github.com/KamitobiHaru/tmux-ime.git ~/.config/tmux-pinyin-bar
```

在 `~/.tmux.conf` 中加入：

```sh
run-shell "$HOME/.config/tmux-pinyin-bar/ime.tmux"
```

然后在 tmux 里按 `Ctrl+B` → `:` 执行 `source-file ~/.tmux.conf`（或重新打开 tmux）。目录名不限，`ime.tmux` 会按自身位置定位其余文件；内部运行时名称使用 `tmux-pinyin-bar`。

首次加载时会：

1. 用 `tools/build_native.sh` 自动编译 `data/librime_shim.so` 和 `bin/ime_client`（需要 `cc` / `clang`）。编译失败时可手动运行该脚本查看报错。
2. 由 librime 首次部署词库（本机约 4 秒，之后使用缓存），部署完成后即可输入。

**前置条件**：桌面系统输入法切到**英文状态**（Linux 的 fcitx5/ibus 用 Shift 或 Super+Space 切换；macOS 选英文输入源），不要让系统中文输入法进入组字态，否则字母到不了 tmux。之后按 `Ctrl+B` → `e` 进入中文组字态。

## 键位

| 按键 | 作用 |
|---|---|
| `Ctrl+B` → `e` | 切换中文组字态／英文态（不用 `Ctrl+Space`，那是系统切键盘布局的快捷键；`Ctrl+B i` 仍是 tmux 默认的「显示窗格信息」） |
| `a`–`z`（含 Shift+字母） | 中文态下输入拼音（大写自动按小写处理），底栏即时显示拼音与候选 |
| `1`–`9` | 选对应编号的候选词上屏；选中前缀词后剩余拼音留在缓冲里继续输入 |
| `'` | 有拼音时是显式音节分隔符，用来区分同音切分，如 `xian` →「先」、`xi'an` →「西安」；无拼音时输出全角引号 `‘`/`’`（成对交替） |
| `Space` | 有拼音时上屏当前高光候选；拼音为空时输入空格 |
| `Enter` | 有拼音时把已敲的拉丁字母原样放进终端（不换行、不选中候选，如中文里夹杂 `subagent`）；拼音为空时透传给终端执行命令 |
| `Left` / `Right` | 有拼音时在拼音中逐字左右移动光标（光标在末尾时不显示标记；右侧字母反色）；拼音为空时透传给终端 |
| `Up` / `Down` | 有拼音时上／下移动高光候选，拼音行随高亮候选更新音节空格；拼音为空时透传给终端 |
| `=` / `-` | 向后／向前翻页（保留为翻页键，不转全角） |
| `Backspace` | 中文态有拼音时删除光标前一个字符；拼音为空时原样透传给终端，删一个汉字或字符 |
| `Escape` | 有拼音时取消当前拼音，留在中文态；拼音为空时把 `Escape` 透传给当前窗格 |
| 中文标点键 | 无拼音时输出全角符号：`!`→`！`、`$`→`￥`、`^`→`……`、`(`→`（`、`)`→`）`、`_`→`——`、`\`→`、`、`[`→`【`、`]`→`】`、`;`→`；`、`:`→`：`、`,`→`，`、`<`→`《`、`.`→`。`、`>`→`》`、`?`→`？`；`"` 交替输出 `“`/`”`。有拼音时先提交当前高亮候选（及剩余拼音）再输出标点 |

**拼音为空时**（包括刚上屏一个词或按 Enter 放下拉丁字母之后），`Enter`、`Space`、数字、方向键、`=`/`-`、`Escape` 都原样透传给终端：回车直接执行命令、退格删一个汉字、空格和方向键正常生效，不会吞键也不会留下幽灵字符。中文态引号键和列出的标点键输出全角符号；`~ @ # % & * + { } | /` 等其他标点仍按 ASCII 透传。英文态下所有按键原样透传；`Ctrl+B` 前缀始终优先于拼音字母绑定，所以中文态下仍能用 `Ctrl+B e` 切回英文。

**整句与前缀**：输入 `kanyixiazhegemulu`，首候选是整句「看一下这个目录」，随后是「看一下」等前缀候选；选中「看一下」后剩余拼音 `zhegemulu` 留在缓冲里，候选变为「这个目录」，继续选就补全整句。末尾未打完的音节按前缀补全（`kanyixiazhegemul` 也能得到「看一下这个目录」）。拼音行会按当前高亮候选的 Rime 拼音提示插入音节空格（`kanyixia` → `kan yi xia`，`xian` 高亮「先」→ `xian`、高亮「西安」→ `xi an`，简拼 `nh` → `n h`）；已有显式 `'` 保留。

**简拼与分隔符**：Rime schema 带简拼和常见拼写容错（`nh` 会给出「你会／你好」，`xa` 候选里有「西安」，`xian` 首候选「先」，`xi'an` 首候选「西安」）。需要原样拉丁字母时按 `Enter` 直接放下。

## 底栏外观与多标签行为

- tmux 状态栏固定 3 行：`status-format[0]` 是拼音行，`status-format[1]` 是候选行，**`status-format[2]`（最贴屏幕底边）是你原有的窗口标签列表**。窗口列表始终在最底，输入栏在它上方；切换中英、拼音变长时行数和候选起点都不变，窗格不跳动。
- **空闲时**：中文态拼音行只显示浅底深字的小标签 `中`，英文态只显示 `En`，候选行留空。
- **字色**：柔和灰蓝底（`colour239`）、暖黄拼音（`colour220`）、浅灰候选（`colour252`），整行用背景色铺满，不继承 tmux 状态栏默认绿色。
- **拼音行与光标**：按当前高亮候选的拼音提示插入音节空格；左右方向键把光标移入拼音中间时，光标右侧字母用反色块（暖黄底深色字）标出，光标回到末尾后标记消失。
- **高光**：默认第 1 个候选即高光，柔青底（`colour66`）＋白色粗体（`colour255`），用上下方向键移动；候选最多显示 9 个，与数字键 1–9 一一对应。
- **分屏与切换窗格**：中文态对整个 tmux 客户端生效，输入总是写进**当前聚焦的窗格**（光标在哪个分屏就落到哪个分屏）。分屏时输入法的两行仍然横跨整个屏幕底部，不缩进单个窗格，也不会遮挡任何窗格内容。中文态只临时截取输入法用到的按键清单（字母、数字、空格、回车、退格、方向键、引号、中文标点键、`=`/`-`、Esc），其余按键原样进窗格；鼠标点击、双击、右键、拖拽、滚轮和点状态栏切窗口与英文态完全一致。切换窗格（`Ctrl+B` 方向键、`Ctrl+B o`、切窗口或鼠标点击）时，未上屏的拼音和候选会立即清空，新窗格从空白状态开始，避免把半截拼音误提交到另一个终端；中文态本身保持开启。
- **窗口标签太多时**：候选独占倒数第 2 行，窗口标签独占最底行，两者互不挤占。
- **窄屏**：按终端实际宽度自动计算能放下的候选数，宁可少显示也不显示半截汉字；更多候选用 `=`/`-` 或上下方向键查看。终端尺寸变化时自动重绘（`client-resized` 钩子）。
- **改配色**：编辑 `bin/ime_ui.py` 顶部的 `BAR_BG`、`TAG_BG`、`PREEDIT_FG`、`HL_BG`、`HL_FG` 等常量后重新加载 `ime.tmux`。

## 架构与性能

```
tmux 按键绑定
  → bin/ime_client（C 小客户端）
  → Unix socket（按 tmux server socket 区分）
  → bin/ime_daemon.py（常驻；状态、Rime 会话、渲染）
       → data/librime_shim.so（C shim，dlopen librime）
       → 一次 tmux 命令批量 set-option / send-keys
```

- 每次按键只做一次 Unix socket 往返；daemon 把 `@ime_*` 和两行 `status-format` 合并成一次 `tmux set-option` 调用，透传只做一次 `tmux send-keys`。
- C shim 除 Rime 按键/候选外，还暴露候选注释（`spelling_hints` 音节切分）、光标位置（`get_caret_pos`/`set_caret_pos`）和上下文；daemon 用候选注释在拼音行插入音节空格，并用光标位置支持中间插入和反色标记。
- 中文态不切换 tmux 的 `key-table`（始终是 `root`）：进入时把 `ime` 表这份输入法按键清单临时绑到 `root` 表，退出时解绑并恢复被覆盖的原有 `root` 绑定，所以鼠标和其他事件仍走 tmux 原生 `root` 绑定。状态临时保存在 `<socket>.rootbindings`，守护进程异常退出后下次启动会自动恢复。
- librime 的 `process_key` 约 0.2 ms/键；端到端中位延迟约 6–7 ms/键，空缓冲透传约 5 ms（含 tmux 绑定调度与状态栏更新）。
- shim 和客户端在本机首次加载时从源码构建，不随仓库提交二进制；若 `bin/ime_client` 不可用，`bin/ime_key.sh` 会退回 `bin/ime_client.py`（慢一些但可用）。
- 守护进程随 tmux server 退出自动清理；如果被手动杀掉，下一次按键会自动重新拉起。

## Rime 词库与数据

- `assets/base_dict.txt`：MIT 许可，来自 [jinxinkingG/tmux-tty-ime](https://github.com/jinxinkingG/tmux-tty-ime)，见 `assets/LICENSE-tmux-tty-ime.txt`。
- `assets/luna_pinyin.dict.yaml`、`assets/essay.txt`：Rime 的 luna pinyin 词表与词频表。
- `assets/rime/`：Rime schema、已生成的 `tmux_pinyin.dict.yaml`（约 11.9 万条）以及 OpenCC 简繁转换数据（默认输出简体）。`tmux_pinyin.schema.yaml` 的 `script_translator` 开启 `enable_sentence`、`enable_completion`、`sentence_over_completion`、`enable_user_dict`，并用 `spelling_hints: 64` + `always_show_comments: true` 提供按候选的拼音音节切分；简拼/容错规则来自 Rime 预设 `pinyin.yaml` 的 algebra。
- 运行时只由 librime 读取本地词库；用户选词记入 `~/.local/share/tmux-pinyin-bar/rime/tmux_pinyin.userdb`（可用环境变量 `IME_BAR_RIME_USER` 覆盖）。没有联网代码，也不训练模型。
- 修改词库后运行：

  ```sh
  python3 tools/build_dict.py && python3 tools/build_rime.py
  ```

  `data/dict.db` 是构建中间产物（已被 git 忽略）；守护进程下次启动会重新部署。

## 已知限制

- 只覆盖 tmux 内的中文拼音和英文直输；浏览器、编辑器等非终端应用不受影响。
- 中文态会截获 a–z（含 Shift+字母），所以在 `vim`、`less`、`nano` 等全屏程序里请先按 `Ctrl+B e` 回到英文态再操作单键命令。
- 首次启动需要部署 Rime 词库（约 4 秒）；修改 schema/词库后首次启动会重新部署。
- 粘贴（bracketed paste）按 tmux 原样进窗格，不参与组字。
- 目标窗格被关闭时会自动清空状态，不会报错。
- 尚未支持日文、韩文、繁中输入；默认简体输出。

## 移植到其他平台

源码没有架构相关代码（POSIX C 的 shim/client + Python daemon），但 `data/librime_shim.so`、`bin/ime_client` 以及可选的本地 `data/lib/` 运行库都是本机编译产物，不会进入 git；目标平台需要自己的 librime 运行库。

- **ARM Linux**：不必在 ARM 上编译，可以用 `aarch64-linux-gnu-gcc` 交叉编译两个 C 文件，并提供 arm64 的 librime 运行库；但必须在 ARM 或 qemu-user 上实测。最省事的做法是把仓库放到 ARM 机器，安装 `librime1t64 build-essential` 后运行 `tools/build_native.sh`（或直接加载 `ime.tmux` 自动编译）。
- **macOS**：需要 macOS SDK / Mach-O 链接器，不能在 Linux 上直接用普通交叉编译器完成，需在 Mac 或 macOS CI runner 上编译并测试：`brew install librime` + `clang`。`tools/build_native.sh` 已在 Darwin 上省略 `-ldl`，shim 会尝试加载 `librime.dylib`；可能还需要处理 Homebrew 库搜索路径（`IME_BAR_LIB_DIR` 或 `DYLD_FALLBACK_LIBRARY_PATH`）。当前未在 macOS/ARM 上验证。

## 卸载

在 tmux **外面**的 shell 里执行（会读回安装前的设置）：

```sh
SOCK=$(tmux show-options -gv @ime_socket)
[ -n "$SOCK" ] && [ -f "$SOCK.pid" ] && kill "$(cat "$SOCK.pid")" 2>/dev/null
# wait for the daemon to restore any temporarily overridden root bindings
i=0; while [ -f "$SOCK.rootbindings" ] && [ "$i" -lt 50 ]; do sleep 0.1; i=$((i+1)); done
rm -f "$SOCK" "$SOCK".* 2>/dev/null
tmux set-option -g status "$(tmux show-options -gv @ime_saved_status)"
tmux set-option -g 'status-format[0]' "$(tmux show-options -gv @ime_saved_sf0)"
tmux set-option -g 'status-format[1]' "$(tmux show-options -gv @ime_saved_sf1)"
tmux set-option -g 'status-format[2]' ""
tmux set-hook -u -g client-resized
for h in after-select-pane after-select-window after-split-window after-new-window after-kill-pane after-break-pane after-join-pane after-swap-pane after-switch-client; do
    tmux show-hooks -g "$h" 2>/dev/null | grep -F 'focus #{pane_id}' | while read -r ln; do
        tmux set-hook -gu "${ln%% *}" 2>/dev/null
    done
done
tmux unbind-key -T prefix e
tmux set-option key-table root
```

再删掉 `~/.tmux.conf` 里的 `run-shell` 行。若还要清除 Rime 用户词频，可删除 `~/.local/share/tmux-pinyin-bar`；删除安装目录即可移除插件文件。

## 本地验收

在装有 tmux、librime 和 Python 的 Linux 本机运行（测试使用独立 tmux socket `imetest` 和临时 Rime 用户目录，不影响现有会话）：

```sh
python3 tools/test_rime.py    # 引擎级：长句/前缀/分隔符/简拼/性能
python3 tools/test_local.py   # 端到端：真实按键绑定、布局、上屏、透传、长句、延迟
```

`test_rime.py` 覆盖 `kanyixiazhegemulu` →「看一下这个目录」、`zhonghuarenmingongheguo` →「中华人民共和国」、`jintianshige` →「今天是个」、`xian` vs `xi'an`、简拼 `nh`/`xa`、前缀选中后剩余拼音继续、候选拼音注释（含长句与简拼）、光标位置编辑、librime 单键耗时。`test_local.py` 覆盖切中英、三行布局、配色、数字／空格上屏、空缓冲透传、上下键高亮、左右键光标插删与反色、音节分词随高亮变化、全角标点与引号交替、Esc 取消/透传、翻页、18 个窗口标签、35 列窄屏、长句整句与前缀流程、分屏与鼠标切窗格、原有 root 绑定（含标点键）恢复、Rime userdb 创建、每键延迟基准。

## 第三方许可与致谢

- [jinxinkingG/tmux-tty-ime](https://github.com/jinxinkingG/tmux-tty-ime)（MIT）：`assets/base_dict.txt`。
- Rime 项目：`luna_pinyin` 词表、`essay.txt` 词频、OpenCC 简繁数据，以及 librime 内核（BSD-3-Clause）。
- `native/rime_api.h` 来自 librime 1.16.1 的公开 C API 头文件（BSD-3-Clause）。
