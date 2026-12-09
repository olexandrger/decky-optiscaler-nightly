<!-- OptiScaler's v10 changelog (the 'nightly' release of optiscaler/OptiScaler) as last reviewed; scripts/optiscaler_review.py replaces it. sha256 6b230cfcf968 -->

# Downloads for Nightly build can now be found [HERE](https://github.com/optiscaler/OptiScaler-nightly/releases)

---
---
---

# WIP Opti v10 changelog - will be updated through time
* Last updated 5 Dec 2026

## MAJOR features with v10

### **All bundled files** have been moved to the `OptiScaler` **subfolder** for a cleaner layout (@cdozdil, @FakeMichau)
- Upscaler, FG, OptiPatcher and other binaries are now in the subfolder - _meaning OptiScaler no longer overwrites game files_
  - **_Only Opti itself, its config and the setup scripts remain in the root as before_**
- Updated the Setup BAT for the new folder layout changes (@TheRazerMD)
- Updated the config for all new changes (@cdozdil, @FakeMichau, @TheRazerMD)
- Added **Streamlined Fetcher BAT** located in the Opti subfolder (@TheRazerMD)
  - _Currently used for autodownloading latest Streamline files from the Streamline SDK repo_

---

### **Integrated Fakenvapi** into OptiScaler (@FakeMichau)
- No longer needs `fakenvapi.dll` bundled with Opti

---

### **New UI Input system** (@cdozdil)
- Should help fix uninteractable Opti overlay in some games, as well as mouse inputs not registering
  - _Some games might still act up, so we'd appreciate detailed reports_

### Redesigned Menu Overlay (@FakeMichau)
- Each option now under its own tab in order to avoid all the options poking your eyes at once
- Custom tab is selected by default and has the most used options enabled by default
  - _Can be customised in Menu - Custom tab_
- Added radio buttons, merged some dropdown options, new tooltips
- Made the menu manually resizeable vertically, added blur to menu background
- Updated bottom left Status with more info, added a separate Quirks/ASI tab when active, specified which spoofing is active (@TheRazerMD)
- Added a FG Ratio slider and sectioned it for easier clicking (@FakeMichau, @TheRazerMD)
- Per shader GPU time breakdowns
- Show DLSSD as the input for ray reconstruction (@cdozdil)

### FPS Overlay modular customisation (@LorenzoKy, @FakeMichau)
- Appearance and layout customization now available under Menu - FPS Overlay
- Added the winning FPS overlay preset (thanks to Voodoo)
- Added options for hiding API and hiding upscaler info for the FPS overlay (@TheRazerMD)

### Added an option to write dumps on crashes and error exits (@cdozdil)
- Helps with diagnosing the issue when the game is crashing or erroring out as the log file isn't always helpful
- Enabled by setting `CreateDumps=true` in **OptiScaler.ini**

---

### Added **DX11 FG support** (@cdozdil)
- Only OptiFG/Upscaler inputs are supported, and performance is limited due to the DX12 interop overhead
- Added experimental Dx11 Hudfix

### Added **Streamline 1 (SL1) DLSSG inputs** support (@cdozdil)
- Experimental as every SL1 version is different, but should let Opti properly hook old SL1 DLSS-FG games when using DLSSG via SL (e.g. A Plague Tale Requiem, Marvel's Midnight Suns, Bright Memory Infinite)

### Implemented Vulkan DLSSG input (@FakeMichau)
- Added support for FSR-FG and DLSSG Vulkan output
- Added Experimental Vulkan FG Hudfix
  - Fixed crashing related to VulkanInstance (@TheRazerMD, thanks to tastyhub)

### Added a custom AMD Flip Meter swapchain (@FakeMichau)
- Only works on RDNA 4 and takes any Nvngx FG to generate the fake frames
  - Uses `DLSSG via Streamline FG Input -> Flip Meter (WIP)`
- _For more than 2x, you need to run a .reg created by Opti and restart the PC (how to undo is also written inside the .reg file)_
- Constant FPS for Flip Meter FG output
  - _Currently works at its best with Enabler, but requires the latest build._
  - It's basically **_fractional ratio FG_**. To get the correct pacing, most of the frames you will see are the fake ones. _In short, you are trading visuals for constant fps._
- Flip meter support on Vulkan - seems to work with above 2x.

---

### Added **DLSSG** as an **FG Output** (@cdozdil)
- **_Real DLSS-FG still requires an RTX 4000+ series GPU_**
- If you plan on using DLSSG outputs (including DLSSG with NvngxFG) – either use the **Streamlined Fetcher BAT** in Opti subfolder to download latest Streamline files
  -  OR manually download latest Streamline SDK, create a `streamline` folder in `OptiScaler` subfolder and **copy all .dll files** from `bin\x64\` into the newly created `streamline` subfolder _(so it ends up in `\OptiScaler\streamline`)_
- Added an in-game toggle for Dynamic MFG (@FakeMichau)

---

### **Refactored FG options**, now with **DLSSG via Nvngx** option (@FakeMichau)
- While DLSSG via SL tapped only into the Streamline resources and used the native vendor swapchains (for FSR-FG/XeFG), the **new DLSSG via Nvngx** option now fully taps into Nvidia NGX and **_uses the Streamline swapchain for frame pacing_** etc.
  - _Also the reason why XeFG isn't supported with "via Nvngx" option, tightly integrated with its own swapchain and XeLL_
- **DLSSG via Nvngx** is recommended for using Nukems, Enabler's FSR3 MFG mod and 2 new options - FSR4-FG and FFX + Enabler
  - Added **FSR4-FG using FFX upgrade**, inspired by #1087, partially based on Nukem's work where FSR3-FG gets upgraded to FSR4-FG on RDNA4 _(otherwise falls back to FSR3-FG, no different from standard Nukems)_
    -  _Might have better performance in some games, as well as frame pacing_
- **_Bit more technical explanation_**
  - Normal flow on a 4090 - Game -> Streamline -> Nvngx -> DLSSG
  - DLSSG Via SL - _Opti pretends to be Streamline, closer to the game, so there's more control_
  - DLSSG Via Nvngx - _Opti pretends to be Nvngx, simpler, acts more like native DLSSG, but is also more restrictive_

### **Added support for Artur’s FSR 3 MFG mod** (@FakeMichau)
- Dispatch flags used for modifying mod options
- Also displays Enabler version in the menu
- Requires renaming DLSS Enabler binary to `dlss-enabler-headless.dll` and putting it **_inside OptiScaler subfolder_**
  - _Older games may have too old Streamline for MFG, in that case follow the DLSSG output steps above as well_
- Added support for Enabler on Vulkan + new RDNA2/3 DLSSG VK glitch workaround

### Added **Nvngx FG Combo - FFX + Enabler combo** mode (@FakeMichau)
- **Mainly for use with FSR4-FG** as otherwise it doesn't make sense
- _Only supported on DX12, no support for Vulkan_
- FFX for the middle fake frame, Enabler for the rest
  - 2x – FFX, 3x – Enabler, 4x - FFX + Enabler, 5x – Enabler, 6x - FFX + Enabler
  - Due to pacing, only odd number of fake frames are able to use FFX

### Reprojection WIP (@FakeMichau)
- Reprojects the game image using new mouse data, kinda like Reflex 2, perceived latency improvement
- Supports DX12 and Vulkan, requires DLSSG via Streamline FG input
- Only works with first person perspective games, only mouse, no controller
  - _If possible, disable any mouse/camera smoothing in the game_

### Added XeFG input and enable Low Latency input/output (@dashdogy, @FakeMichau)
- XeFG input lets a game's own XeSS FG feed any FG output.
- The FG output now sets the latency output (XeFG: XeLL, DLSSG: Reflex, FSR-FG: AntiLag 2 on AMD, Reflex on NVIDIA, XeLL on Intel)
- Allow Reflex and AntiLag 2 as the low latency output with XeFG
- Added Dynamic MFG for the XeFG output
- Added Use target as cap and nearest rounding without a cap to Dynamic MFG

---

### Added the ability to load custom DLLs and use the Plugin API (@FakeMichau)
- For custom upscaler DLLs, for more info check https://github.com/optiscaler/OptiScaler/commit/de2626f1ba0c42507d262a7c3c0f2ca60dd8fe29
- For custom DLSSG DLLs, for more info check https://github.com/optiscaler/OptiScaler/commit/941ce6a1c12f16fec5dfec2898a027fdce06dd2c
- Added custom DLSSD support

### Plugin API (@FakeMichau, @cdozdil)
- Ability for plugins to register a tab, use the config file and log
  - Readme available here - [README.md](https://github.com/optiscaler/OptiScaler/blob/master/plugin_sdk/README.md)
- Additional options added by @dashdogy
- Accept game HUDless from Opti.Hudless NGX parameter
- Let ASI plugins register custom providers
- Show custom name in the FPS overlay when using a custom provider

---

#### More intricate FSR4 INT8 forcing system (@FakeMichau)
- Expected to be more futureproof compared to the 0.9 one
- If you want to use FSR4 INT8 on unsupported GPUs (Nvidia, Intel etc), then set `Fsr4GpuSupport=2 (or 3 or 4)` in **OptiScaler.ini** depending on which model _(2 is full INT8, 3 is INT8-2 for RDNA2, 4 is INT8 Lite)_
- Added option for loading custom amdxc64.dll (@FakeMichau)
- Clamp color inf values when using FSR 4 INT8 (@FakeMichau)
  - _INT8 builds don't handle inf colors while FP8 does. This causes a virus like glitching that spreads over the image._

---

#### Added ability to **use XeLL on non-Intel GPUs** without using XeFG (@FakeMichau)
- _Requires using the XeFG swapchain, but FG itself is not active._
- **_Force XeLL_** in the overlay under Fakenvapi, or `ForceXeLL=` option in **OptiScaler.ini**
- **_Kinda irrelevant now with LL inputs/outputs_**

#### Extract depth and MVs for XeSS inputs in Unreal Engine games (@FakeMichau)
- Should allow you to use XeSS in UE games without having to worry about it being unsuitable for FG or DLSS/FSR2/FSR3
  - _Might cause issues in some games, so please make a detailed report with logs_

---

#### Added a **basic notifications system** (@FakeMichau)
- Notify about some upscaler issues, late Streamline hooking, when RTSS Reflex injection is enabled with XeFG etc.

#### Added BaBa Neural sharpening (@kedaitinh12, @cdozdil, @LorenzoKy)
- A small neural network, ported from Barbatos' Neural Sharpen for ReShade (MIT), that only touches the luma and skips aliased edges and fireflies.
- Motion Adaptive Sharpness works with it. HDR games are handled (the network works on perceptual luma). D3D11, D3D12 and Vulkan.

#### Added OptiSharpen Neural sharpener (@cdozdil)
- Small neural network sharpener trained for OptiScaler, supports DX11, DX12 & Vulkan
- Only touches luma, same maths for SDR and HDR. Strength 0.5 is the trained strength.

#### **Massive code revamp, refactoring, cleaning** that will make it easier to maintain the code and add features in the future (@FakeMichau, @cdozdil)
- _Macro additions, added IdentifyGpu, factored out DX12 shaders/downscalers into common code, refactored DX11 shaders, refactored VK shaders, refactored Vk w/Dx12 upscalers, better HDR management, more Dxgi exports enabled, a bit better resource ownership for Dx12 Imgui menu etc._

---

## Minor features with v10

- Added a **magnifier** for maximum pixel peeping (@FakeMichau)
  - _Should support all upscalers_
  - Can be enabled from the Magnifier section in Opti Overlay
- Fixed GPU detection and Reflex timings overlay on native Vulkan games (@Astyyyyy)
- Hash game exe when making a report (@FakeMichau)
- Use DXVK interop for GPU info detection (@FakeMichau, @Astyyyyy)
- Added option for **Overlays using the theme** (@cdozdil)
  - _Set if you want the FPS overlay to also use current accent colour theme_
- Disable HUDFix in games that are known to have issues (@FakeMichau)
- **Faster upscaler context switching** (@FakeMichau)
- Send notification if trace logging is enabled for an extended period of time (@FakeMichau)
- Added **HDR16 check** to the menu for **DLSSG** (@FakeMichau)
- **Reworked spoof skipping** in order to avoid some race condition issues (@FakeMichau)
- Kill native AL2 if SL Reflex is hooked (@FakeMichau)
- Per shader GPU time breakdown for DX11 and DX12 for now (@FakeMichau)
  - _Also show OS shader's name in GPU time breakdown_
- Fixed GPU probe recursion with dxvk-nvapi (@levzzz5154)
  - _Fixes adapter identification on Linux_
- Fixed some Luma mod related issues (@cdozdil)
- Bind active Streamline plugins and correct graphics resource handling (@wilsjo2)
- Don't treat 0x0 swapchains as overlay calls (@kebas3)
- Allow loading reshade as d3d12-ReShade64.dll (@FakeMichau)
- Sim based fps limiter (@FakeMichau)
  - _Meant to be the lowest latency fps limiter possible by delaying the CPU frame. If you have access to AL2 or Reflex then you should be using them instead for limiting fps._
- Refactored Vulkan extensions handling (@Astyyyyy)
- Resolved slSetFeatureLoaded for the DLSSG input's hooks (@dashdogy)
- Treat DXGI success statuses as success when creating swapchains (@felipegakkeku)
- Allow Pascal to run FSR4 (@amanhooda98, @FakeMichau)
- Handle ReShade and Special K proxies, give Streamline the real device (@cdozdil)
- Give the game's Anti Lag 2 proxy the device it initializes with (thanks to realdody)
- Allowed using an upscaler in place of DLSSD in select games (@FakeMichau)
- Detect Nvidia GPUs without a display on dxvk-nvapi from Wine's PCI registry (@cdozdil)
- Don't release RCAS_Dx11's cached depth and motion vectors, it holds no reference to them (@Le-Vagabond-gh)
- Hook the real factory behind ReShade's proxy (@cdozdil)
- Sharpening GPU time shows the shader that ran instead of always RCAS (@LorenzoKy)
- Updated FSR3.1 preset values (thanks to weathertop)
- Streamline gets ReShade's proxy device when Opti loaded ReShade (@cdozdil)
- Added a notification about MacType (@FakeMichau)
- Fixes around DXVK on Windows on AMD (@FakeMichau)
- Fix XeLL device selection with ReShade (@williamstosh)
- Changed some SkipSpoofing from Global to Thread (@TheRazerMD, thanks to qlum)
- Keep the D3D11 feature levels Metro Redux asks for (@dashdogy)
- Allow for using Agility SDK dll that is newer than what Opti ships with (@FakeMichau)
- Added VK_EXT_cooperative_matrix_maintenance1 when supported (@FakeMichau)
- Rayman Legends Retold getting the UbiSlop treatment (@FakeMichau)
  - _Fixes the crashing related to custom FSR3 input_
