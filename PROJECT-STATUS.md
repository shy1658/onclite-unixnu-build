# 红米7 (onclite) 运行 iPadOS 17.7.11 — 项目交接文档

> 状态：**暂停，固件卡在 DXE Core 加载阶段。** 内核与 payload 已能完整产出。
> 本文档是接手者的入口，先读完再动手。

---

## 1. 目标

在 **红米7 (codename `onclite`)** 真机上运行 **iPadOS 17.7.11 (UniXNU)**。

启动链：

```
lk2nd (AArch32 @ 0x8F600000)
  → BootShim (切 AArch64 EL1，重定位 FD)
    → PrePi (SEC，跑通)
      → DecompressFirstFv (LZMA，跑通)
        → LoadDxeCoreFromFv  ← ★ 卡在这里，无限重启
          → DxeCore
            → 驱动调度 → UniXNU / DarwinBoot → iPadOS
```

## 2. 硬件

| 项 | 值 |
|---|---|
| SoC | Qualcomm Snapdragon 632 / **MSM8953**，Kryo 250 (Cortex-A53) 8 核 |
| 架构 | AArch64 |
| **内存** | **4 GB**（不是 3GB，已实测纠正） |
| 屏幕 | 720×1520 (19:9)，Novatek NT36672A / Synaptics DSX |
| 显示控制器 | MDP5（`0x01A00000`） |
| 存储 | eMMC 5.1 |
| 看门狗 | APCS WDT0 (`0x0B017000`) |

完整内存映射与 MMIO 表见 fork 自带文档：
**`edk2-msm-onclite/Documentation/devices/onclite.md`** —— 信息密度极高，接手先读这个。

## 3. 平台关键常量

```
DXE Heap            0xA0000000 – 0xBE000000  (480 MiB, WRITE_BACK 可执行)
PcdUefiMemPoolBase  0xA0000000
PcdUefiMemPoolSize  0x1E000000
UEFI FD             0x9C000000 – 0x9E000000  (32 MiB)
CPU 向量            0x9FF8C000 (4 KiB)
MMU 页表            0x9FF8D000 (12 KiB)
UEFI 栈             0x9FF90000 (256 KiB)
Framebuffer         0x90000000 (8 MiB, stride 2880)
APCS 看门狗         0x0B017000
GICv2               0x0B000000 (D) / 0x0B002000 (CPU)
```

描述符表：`Silicon/Qualcomm/msm8953/Library/PlatformMemoryMapLib/PlatformMemoryMapLib.c`
（30 条，数组上限 `MAX_ARM_MEMORY_REGION_DESCRIPTOR_COUNT = 128`，不会溢出）

## 4. 当前状态

### 4.1 已跑通

| 阶段 | 状态 | 说明 |
|---|---|---|
| lk2nd → BootShim | ✅ | 彩条诊断条可见（蓝/绿/黄/品红） |
| PrePi 栈与 MMU | ✅ | |
| FrameBuffer 控制台 | ✅ | DEBUG 输出可见 |
| `PlatformPeim` | ✅ | |
| `DecompressFirstFv` (LZMA) | ✅ | 打补丁后成功 |
| 内核编译 | ✅ | XNU + DriverKit 头文件预取已解决 |
| `payload.img` | ✅ | 192 MiB FAT，含 kernel.macho / ADT |
| 设备树生成 | ✅ | 7 项修复全部完成（见 §6） |

### 4.2 卡点：DXE Core 加载阶段无限重启

设备输出停在：

```
Renegade Project edk2-msm (AArch64) Firmware onclite [17:33:48 Dec 11 2026 - v6]
PlatformPeim In
PlatformPeim Out: Success
ProcessLibraryConstructorList Out
DecompressFirstFv In
DecompressFirstFv Out: Success        ← LZMA 修复生效
LoadDxeCoreFromFv In
PREPI-DBG: image info returned Success, size 0x22000
PREPI-DBG: image buffer at BA905000
（此后无限重启）
```

**定位**：崩溃在 `PeCoffLoaderLoadImage()` 内部，即 PE 各 section 从 FV 拷进缓冲区的那一步。
**机理**：访存异常 + APCS 看门狗复位。

## 5. 排查记录（避免重复踩坑）

### 5.1 已排除

| 假设 | 结论 |
|---|---|
| 页表被覆盖 | **排除**。页表固定在 `0x9FF8D000`，不在内存顶部 |
| 内存描述符数组溢出 | **排除**。30 条 / 上限 128 |
| 缓冲区地址越界 | **排除**。`0xBA905000` 在 DXE Heap 内，合法 |
| FD 保留区被覆盖 | **已修**。FD 改 `MEM_RES` 后缓冲区从 `0x9D8C0000`（FD 内）挪到 `0xBA905000` |
| LZMA 无解码器 | **已修**。给 PrePi 注册 `LzmaCustomDecompressLib` |

### 5.2 仍在怀疑

1. **源/目标重叠** —— FV 内的 PE 数据指针与目标缓冲区重叠，拷贝把还没读的字节覆盖
2. **某个 section 的 `VirtualAddress` / `SizeOfRawData` 异常** —— 读或写越界，MMU abort
3. **`VirtualSize` 超过分配大小** —— `ZeroMem` 补零写出缓冲区尾
4. **DxeCore 无重定位表** —— 若 `BASERELOC` 缺失，必须按 `ImageBase` 装载，`0xBA905000` 就是错的

### 5.3 可用的诊断工具（都在本仓库 `scripts/`）

| 脚本 | 作用 |
|---|---|
| `patch-prepi-dbg.py` | PrePiLib 插桩（源/目标地址、各步状态） |
| `patch-basepecoff-dbg.py` | BasePeCoff 7 处插桩（section 循环逐节打印） |
| `dump-dxecore-pe.py` | **离线解析 DxeCore PE 头 + 模拟加载**，不用烧机即可判越界 |
| `patch-ultimate-diag.py` | 一次性全链诊断（含看门狗关闭） |
| `patch-wdt-diag.py` / `fix-freeze-on-fault.py` | 看门狗寄存器诊断 / 异常时冻结 |
| `fix-mapdepth.py` | `MAX_MAP_DEPTH` 溢出修复 |
| `patch-gcd-*.py` | GCD 内存服务初始化逐段插桩 |

**优先跑 `dump-dxecore-pe.py`**——它能直接告诉你 section 落点是否越界、有无重定位表，是性价比最高的一步。

## 6. 设备树修复清单（已完成，勿回退）

UniXNU 的 `devicetree.py:378` 只认**根节点直接子节点**的 `/cpus`。onclite 原始 DTS 把它放在 `&soc` 里，且 reg 是 4 cell、无 timebase、无 `/psci`。完整修复：

1. `msm8953.dtsi` 首行 `/dts-v1/; /plugin/;` 与 `onclite.dts` 冲突 → 剥头部指令
2. dtsi 里 `soc {` 无标签 → 补 `soc: soc {`
3. `cpu@0` 重复 `device_type` → 同节点属性去重
4. `watchdog` 标签重复 + `mmc@07824000` 双份 → 重复节点折进 `/soc`
5. 根节点补 `#address-cells=<2>` / `#size-cells=<2>`
6. `board.toml`：`chip_id = "0x15d"`（设备 DTB 的 `qcom,msm-id` 低 16 位）
7. **`/cpus` 移到根节点** + `#address-cells=<1>` / `#size-cells=<0>` +
   每 cpu `reg = <0xN>`（单 cell）+ `timebase-frequency = <19200000>`（高通 19.2 MHz）+
   根级 `psci { compatible = "arm,psci-1.0"; method = "smc"; }`

## 7. 构建方法

### 7.1 云电脑（Ubuntu）

仓库：`shy1658/onclite-unixnu-build`，含 `scripts/build-onclite.sh`（CI 与手动跑同一份）。

```bash
# 固件
cd ~/onclite-build/edk2-msm-onclite
./build.sh --device onclite --release RELEASE
# 产物：boot-onclite.img、workspace/Build/onclite/RELEASE_CLANG38/FV/MSM8953_UEFI.fd

# 内核 + payload
cd ~/onclite-build/UniXNU
./unixnu payload -D ../UniXNU-onclite -j 4 --init-data --unique-chip-id 0x8011
# 产物：out/onclite/ipados-17.7.11-21H461/onclite/payload/payload.img
```

### 7.2 固定 commit

| 仓库 | commit |
|---|---|
| UniXNU | `7b1237932be1c66c85b39ddb702e1473deb1cc3b` |
| UniXNU-onclite | `3fdceedfb8818db05e8452206aa30101e8593de9` |
| edk2-msm (onclite 分支) | `3aea0f807233d8aec683bed67ab6a5e62702058d` |
| 内核源 (xnu_revision) | `d8b80295118ef25ac3a784134bcf95cd8e88109f` |

### 7.3 烧录

```bash
fastboot flash boot boot-onclite.img
fastboot reboot
# 或在橙狐 Recovery 里刷 boot 分区（boot 分区已备份）
```

## 8. 构建环境坑（云电脑已解决）

| 坑 | 解法 |
|---|---|
| `needrestart` 交互卡住 | `$nrconf{restart} = 'l'` + `DEBIAN_FRONTEND=noninteractive` |
| openssl 测试子模块递归拉取卡死 | 分层非递归拉取（跳过 boringssl/wycheproof/krb5/pyca） |
| freetype 来自 gitlab.freedesktop.org 不通 | 换 GitHub 官方镜像（`6a2b3e40`），它是 `[Components]` 硬依赖 |
| `xnu_revision` 键名带引号 | 正则加 `"?` |
| ArmCpu 补丁早于 fetch | 移到 fetch 后，glob 匹配 out tree 副本 |
| `prepare-xnu-source.py` SSL EOF | git 稀疏克隆 + wget 预取 26 个 DriverKit/TrustCache 头文件 |
| ccache 路由到 MIG | 撤除（`MIGCC := $(CC)` 会让 MIG 编 clock.h 失败） |
| `arm64_platform_sleep_hook` 未定义 | `= nullptr` + 调用处改 `sleep == 1 && arm64_platform_sleep_hook &&` |
| git push TLS 被拦 | GitHub REST API + PAT 上传（或临时 http header，见下） |

**每次改 `.github/workflows/*.yml` 前必须跑** `scripts/check-workflows.sh`（actionlint）。

## 9. Git / 网络注意

- **本地 main 与 origin/main 曾是两条独立历史**（Windows 工作区 vs 云电脑各提交过同内容）。
  正确做法：从 `origin/main` 开分支 → 只加新文件 → `--ff-only` 合并 → 推。**绝不强行合并两条历史**。
- push 用临时 header（凭据不落盘）：
  ```bash
  git -c credential.helper= -c http.extraHeader="Authorization: Basic $(printf 'x-access-token:TOKEN' | base64 -w0)" push origin main
  ```
- 云电脑上 `raw.githubusercontent.com` 是通的（`wget` 可拉脚本）；
  Windows 工作区里到 raw 的 curl/urllib 会 SSL 失败。
- GitHub 单文件上限 100 MB（>50 MB 告警）。`payload.img` 192 MB 必须分卷。

## 10. 后续路线（DXE Core 修好之后）

`unixnu bootimg` 只吃 Mu-Silicium 布局的 UEFI，当前是 edk2-msm。两条路：

### 路线 A：polaris 式 ESP 路线（推荐先试）

edk2-msm 固件 + 把 UniXNU/DarwinBoot 放 userdata 的 FAT 分区启动。
不需要 UEFI 移植，但要单独产出 `.efi` 并解决固件侧启动入口。
先例：`docs/devices/polaris.md`。

### 路线 B：集成进 edk2-msm 固件卷

往 `onclite.dsc` / `.fdf` 加 6 个模块：

- `UniXNUPkg/Application/UniXNU/UniXNU.inf`
- `UniXNUPkg/Driver/UniXNUDxe`
- `DarwinBootPkg/Driver/DarwinBoot.inf`
- `UniXNUPkg/Driver/UniXNURamDiskDxe`
- `MdeModulePkg/.../DiskIoDxe`
- `FatPkg/EnhancedFatDxe/Fat.inf`

另写一个小驱动，把平台 FDT 的 `/chosen/linux,initrd-*` 转成
`UniXNURamDiskDxe` 依赖的 initrd HOB（GUID `DAEE82E6-8090-4E72-BFB9-78C13CD4E359`）。
之后可直接 `unixnu bootimg --fd`。

## 11. 待办

1. **[首要]** 用 `scripts/dump-dxecore-pe.py` 离线分析 `DxeCore.efi`，判定 section 落点
   是否越界 / 有无重定位表。这一步不用烧机，最快出结论。
2. 若离线分析无果，用 `patch-basepecoff-dbg.py` 插桩版固件烧机，
   把 7 行 `PREPI-DBG:` 输出抄下来分析。
3. 显示参数适配：ADT 伪装 iPad7,1 / 2732×2048，实机 720×1520 (19:9)。
4. 触摸 / 背光适配。
5. 路线 A 或 B 的 payload 加载链。

## 12. 参考

- fork 自带硬件文档：`edk2-msm-onclite/Documentation/devices/onclite.md`
- UniXNU 移植要求：`docs/porting/uefi-firmware`
- polaris 先例：`docs/devices/polaris.md`
- Renegade Project edk2-msm：https://github.com/edk2-porting/edk2-msm
