# ZWRT 云编译 · ZTE ZXHN G7615V2（本机灯位映射验证固件）

基于上游 [fxfall/ZWRT](https://github.com/fxfall/ZWRT) `master` 分支，用 GitHub Actions
云端编译一份 G7615V2 固件。**插件基线与 [Nattsu39/ZWRT-builder](https://github.com/Nattsu39/ZWRT-builder)
保持一致**。本仓库叠加本机 BOM 灯位映射覆盖层用于真机验证；其余灯位与运行时灯效跟随上游。

> 上游已删除 `next` 分支（只保留 `master`）并重整仓库结构：`zte-pon-tools` 迁到
> `package/zte/zte-pon-tools`，zx279133 的 `base-files` 合并进共享的
> `target/linux/zte/base-files`。下文"已合入 `next`"的历史记录与提交号沿用合入当时的
> `next` 时代 SHA，内容均已随 `master` 基线继承。

## 本仓库叠加的灯位映射（真机实测 vid=77）

### 面板灯（GPIO 灯 `GPIO_ACTIVE_LOW`；光纤灯走 PWM）

| 面板灯 | 走线 | DTS 节点 / 角色 | 接管进程 |
| --- | --- | --- | --- |
| 电源灯 | gpio1.6 | `led-power` | 原生 LED 子系统（boot/upgrade） |
| WLAN 灯 | gpio1.13 | `led-wlan` | fork 私有播种：netdev `phy0-ap0`（2.4G）`link tx rx`，LuCI 可删，删后回退 DTS `phy0tpt`；不进上游 PR |
| 宽带灯 | gpio1.12 | `led-net` / `net` | `zte-pond` net 角色：拨号路由模式跟随 WAN 三态，桥接/透明回退 PON；上游 `next` 已合入（`b795858517`） |
| 光纤接入灯 | PWM 通道 3（p0-13） | `led-pon` / `pon`，标准 `pwm-leds` | `zte-pond` pon 角色（无光熄灭 / 注册中 2Hz 闪 / O5 常亮），上游 `next` 已合入 |
| 光信号红灯 | gpio1.11 | `led-los` / `los` | `zte-pond` los 角色 |
| 下联光（FTTR） | ZX279201 gpio1 | `led-fttr` / `fttr` | `zte-fttrd` 原生接管，上游已合入，fork 直接继承 |
| WPS | gpio0.6 | `led-wps` | 原生 LED 子系统；会话期 helper 上游 `next` 已合入（`b795858517`），`gpio0.6` 为本机 BOM DTS 增量 |

> 上游 `next` 已合入：`led-net`（gpio1.12）改名、PWM3 反相 `led-pon` 节点、WPS/rfkill 按键绑定、
> `kmod-leds-pwm` 板级包，以及上面的 net 灯 WAN 跟随与 WPS 会话灯。覆盖层 `scripts/fix_g7615v2_lamps.py` 只保留本机 BOM 批次增量：

1. 按本机 BOM 批次互换电源 / WLAN GPIO：电源 `gpio1.13→gpio1.6`、WLAN `gpio1.6→gpio1.13`，
   WLAN 节点保留 `phy0tpt` 原生触发；
2. WPS `gpio0.5 → gpio0.6`。

### 宽带灯跟随 WAN 上行（上游已合入）

net 灯 WAN 三态跟随（在线常亮 / 拨号闪烁 / 离线熄灭）与桥接、透明模式回退 PON 注册状态，
已由上游 `next` 合入（`b795858517`，PR #662），随基线继承，本仓库不再保留对应注入脚本。

### WPS 会话灯（上游已合入）

PBC 会话期间闪烁、会话结束 / 超时 / 兜底后熄灭的 helper，以及 `40-wps_ap` 的 precheck/on
委托、单实例去重，已由上游 `next` 合入（`b795858517`，PR #662），随基线继承，本仓库不再保留对应注入脚本。

> 面板按键（WPS 键 gpio0.0/`KEY_WPS_BUTTON`、无线开关 gpio1.14/`KEY_RFKILL`）已由上游
> `next` 合入，本仓库不再打按键补丁。

本仓库**不**另加 shell 轮询守护进程，**不**裸写 `pwmchip0/pwm3`，**不**移除无线灯的
`phy0tpt` 原生触发。

### USB 接口（真机实测 vid=77）

U 盘实测（`058f:6387` Generic Mass Storage），面板共 2 个 USB-A 口：

| 面板口 | DTS 节点 / 控制器 | 平台地址 | PHY | 内核总线 / 枚举节点 | 速率 · 协议 | 供电 |
| --- | --- | --- | --- | --- | --- | --- |
| USB 3.0 | `&usb2` / `15008000.usb` | 0x15008000 | `usb2_phy` @0x15004000 | bus2（SS 根 hub）/ `2-1` | 5000 Mbps SuperSpeed · 3.10 | 800 mA |
| USB 2.0 | `&usb3` / `15010000.usb3` | 0x15010000 | `usb3_phy` @0x1500c000 | bus3（HS 根 hub）/ `3-1` | 480 Mbps High-Speed · 2.10 | 200 mA |

- **节点名与速度相反**：`&usb2` 实际是 3.0 口，`&usb3` 实际是 2.0 口；后续写补丁 / 文档以真机枚举为准。
- 系统里 4 个 root hub 是每个 xHCI 拆出的 2.0 + 3.1 双逻辑总线，物理口仍为 2 个；2.0 口的闲置 SS 总线 bus4 未接面板。
- USB 指示灯 1 颗（`green:usb` / gpio0.13），`usbport` 触发源同时挂 `usb2_port1`、`usb3_port1`。
- 速率由控制器 / PHY / 面板走线决定，DTS 节点名不改也不影响速度；本仓库不为 USB 另打补丁。

## 上游评审结论（PR #583 已关闭）

| 改动 | 上游处理 | 未合入 / 合入原因 | 本仓库处理 |
| --- | --- | --- | --- |
| ZX279201 GPIO 方向位（`0x38` 高半字，`DIR_SHIFT=16`） | 已合入 `next`（`a42384d`） | 与 `zte,gpio-init`（`0x00ff00ff`）语义交叉印证，`zx279201.o` 零告警 | 直接继承，不重复打补丁 |
| DTS 新增 `led-fttr`（`<&zx279201 1 GPIO_ACTIVE_LOW>`） | 已合入 `next`（`a42384d`） | 与 `zte-fttrd` 原生 `green:fttr` 控制闭环 | 直接继承 |
| gpio1.12 改名 `led-net` / `net`，PWM3 反相 `led-pon` 节点，`kmod-leds-pwm` 板级包 | 已合入 `next`（`82131b8be8`） | 标准 `pwm-leds` 节点交给 `zte-pond` 原生接管，不再由 shell 裸写 PWM | 直接继承，脚本不再重复注入 |
| WPS 键 gpio0.0/`KEY_WPS_BUTTON`、无线开关 gpio1.14/`KEY_RFKILL` 按键绑定 | 已合入 `next`（`b3e4a5ecde`） | 走系统原生 `rc.button` 热插拔链路 | 直接继承，脚本已删除 |
| 7 个 shell 轮询服务（`zte-pon/wlan/internet-led` + `98-zte-status-led`） | 未合入 | 硬编码 `board_name`；1–3s 高频轮询 ubus；与原生 `zte-pond` / `phy0tpt` 冲突；绕过 `leds-pwm` 裸写 `pwmchip0/pwm3` | 不保留、不再提交同类脚本 |
| 电源 / 无线 `gpio1.6` ↔ `gpio1.13` 对调并删除 `phy0tpt` | 未合入 | 存在 `#86` 与 `#180/#414` 批次 BOM 分歧，单向翻转会破坏 `#86` 批次；且会移除内核原生无线触发 | 本固件按本机批次对调电源/WLAN GPIO（power=1.6、wlan=1.13），但**保留** `phy0tpt`；此对调不进上游 PR |
| net 灯 WAN 跟随（事件订阅、桥接回退）、WPS 会话 helper | 已合入 `next`（`b795858517`，PR #662） | 复用原生守护进程与 `rc.wps` 链路，无后台监听、无常驻；PR 不含 WLAN 改动 | 随基线继承，本仓库不再保留对应注入脚本 |
| WLAN 灯 2.4G netdev 播种（`phy0-ap0`） | 不进上游 PR | 一颗灯只能绑一个 netdev，无常驻进程无法双频合并；仅本机 fork 由 builder 脚本注入 | 永久保留在本仓库，不提交上游 |

> ⚠️ **BOM 注意**：上游存在两批硬件，电源 / WLAN 互换方向、WPS GPIO（gpio0.5 vs gpio0.6）
> 都可能不同。本固件只适合 **本机这一批**：power=gpio1.6、wlan=gpio1.13、wps=gpio0.6。
> 刷机后若某颗灯失控，说明是另一批 BOM，不要在本仓库基础上继续叠加改动，应回退原厂灯位。

## 配置拼装（对齐 Nattsu39/ZWRT-builder）

有效 `.config` 由工作流按以下顺序拼装：

```
configs/my.config          # 机型三行 + initramfs 救砖镜像
configs/common.config      # 防火墙4、fwupdate、ttyd、UPnP、WOL、zte-iptv/pon、flowproxy、诊断工具等基线
configs/wifi-mt76.config   # MT7916 开源 mt76 无线驱动（kmod-mt7915e / mt7916-firmware / wpad / caldata）
```

- `configs/common.config`、`configs/wifi-mt76.config`、`configs/kmod-exclusions.conf`
  以及 `scripts/prune-kmods.py`、`scripts/patch-upstream.py` 取自 Nattsu39/ZWRT-builder，
  保持与他站点发布的 `zwrt-zte_g7615v2-mt76-*.zip` 同一套包选择与裁剪规则。
- `luci-app-zte-pon`（LuCI PON 状态页与 `luci.zte-pon` ubus）与 `jsonfilter` 作为基线
  保留；本仓库不自带 LED 守护进程。
- 编译开启 `CONFIG_ALL_KMODS=y` 后，由 `prune-kmods.py` 按 `kmod-exclusions.conf`
  裁掉板型上不存在的硬件 kmod（声卡 / 视频 / CAN / 其他无线网卡 / 桌面 PCIe 网卡等）。
- 构建使用 `IGNORE_ERRORS=m`：内置（=y）与内核失败保持致命，仅放行零散的外置 =m kmod。

## 仓库结构

```
.
├── .github/workflows/build-zwrt.yml   # GitHub Actions 编译流水线
├── configs/
│   ├── my.config                      # 机型种子（三行 + initramfs）
│   ├── common.config                  # 编译加速与插件基线（取自 Nattsu39）
│   ├── wifi-mt76.config               # MT7916 开源 mt76 驱动（取自 Nattsu39）
│   └── kmod-exclusions.conf           # 无关硬件 kmod 裁剪规则（取自 Nattsu39）
├── scripts/
│   ├── fix_g7615v2_lamps.py            # 本机 BOM 增量：电源/WLAN GPIO 互换 + WPS 0.5→0.6（节点级定位 + 校验，幂等）
│   ├── patch_g7615v2_wlan_led.py      # fork 私有：WLAN 灯 2.4G netdev 播种（phy0-ap0），不进上游 PR
│   ├── patch_g7615v2_fwupdate_defaults.py # fork 私有：fwupdate 出厂默认指向本仓库 Releases + 型号关键词
│   ├── patch-upstream.py              # 上游兼容性补丁（取自 Nattsu39，幂等）
│   └── prune-kmods.py                 # 无关 kmod 裁剪（取自 Nattsu39）
└── README.md
```

## 工作流程

1. 检出本配置仓库；
2. 克隆 `fxfall/ZWRT@master`（可在 Dispatch 界面改分支 / SHA）；
3. 套用上游兼容补丁 + 本机 BOM DTS 增量 + WLAN 2.4G netdev 私有播种；
4. feeds 更新安装、拼装 `.config`、`defconfig`、裁剪 kmod、`prereq`；
5. `make download` 后 `make IGNORE_ERRORS=m -j` 编译；
6. 把 `bin/targets/zte/zx279133/` 产物发布到本仓库 GitHub Release。

### Fork 镜像同步（`154038274/ZWRT`）

定时/手动编译且上游有变动时，工作流把上游 `master` 镜像强推到 fork
`154038274/ZWRT`（`master` 为纯上游镜像；fork 上的补丁分支
`g7615v2/pwm-pon-led` 不在推送范围内，不会被覆盖）。跨仓库推送用仓库 secret
`FORK_SYNC_TOKEN`（需 `repo` 写权限）；secret 缺失时该步仅告警跳过，不影响编译。

产物一般包含：

- `*-squashfs-sysupgrade.bin`：日常升级包（已在 ZWRT 上刷机过）；
- `*-initramfs.itb`：内存引导 / 救砖镜像（首次刷机或救砖用）；
- `*-rootfs.cpio.gz` 与 `*.manifest`、`buildinfo`。

## 固件更新检测（luci-app-fwupdate）

流水线产出的固件与 Release 兼容路由器里 `luci-app-fwupdate` 的更新检测：

- **版本号**：`CONFIG_VERSION_CODE=r<工作流运行号>-<上游短SHA>`，计数随每次构建递增，旧固件计数恒更小，可被判定为“有新版本”。
- **产物命名**：sysupgrade 镜像按 fwupdate 约定命名为 `...-sysupgrade-r<count>-<hash>.bin`，供检测正则匹配；资产 SHA-256 由 GitHub 在 `digest` 字段提供。
- **出厂默认（脚本 `scripts/patch_g7615v2_fwupdate_defaults.py` 固化）**：写入出厂 `/etc/config/fwupdate`，刷机/恢复出厂不丢、LuCI 可改：
  - `repo=154038274/zwrt-g7615v2-led-fix`：检查与下载直接走本仓库 GitHub Releases，sysupgrade 资产自带 SHA-256 `digest`。
  - `device_match=g7615v2`：手动关键词子串匹配，命中镜像名 `...zte_g7615v2-...`。
- **兜底**：`api_url`、`mirror`、`proxy` 均留空；路由器若直连 GitHub 不通，可在 LuCI 页填下载镜像 `mirror` 或 HTTP `proxy`。

## 使用步骤

1. 仓库 **Actions** 页选择 `Build ZWRT G7615V2 (LED fix)`，点 **Run workflow**；
2. 首次编译约 45–90 分钟，完成后在仓库 Releases 下载固件；
3. 刷机前备份原厂配置；sysupgrade 保留配置升级，救砖走 initramfs / TTL 流程。

## 上游参考

- 固件源码：<https://github.com/fxfall/ZWRT>
- 灯位问题：<https://github.com/fxfall/ZWRT/issues/414>
- 上游合入：<https://github.com/fxfall/ZWRT/pull/662>（net 灯 WAN 跟随、WPS 会话灯）已合入 `next`（提交 `b795858517`）；WLAN 2.4G netdev 播种为本仓库私有，未进上游
- 已关闭的灯位 + 服务评审 PR（历史参考）：<https://github.com/fxfall/ZWRT/pull/583>
- 对齐的云编译仓库：<https://github.com/Nattsu39/ZWRT-builder>
