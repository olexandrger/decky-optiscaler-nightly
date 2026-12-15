/**
 * Basic mode: a handful of controls that each drive several INI keys.
 *
 * OptiScaler's real configuration is split across keys that only make sense
 * together — an upscaler choice is a backend id plus an FSR4 flag, frame
 * generation is an input plus an output. Basic mode presents the combination.
 */

import type { ConfigValues, GpuInfo, OptionChange, OptionMeta } from "../types";
import { AUTO, effectiveValue, isAuto, labelFor } from "./values";

export interface Preset {
  id: string;
  label: string;
  description?: string;
  /** Written when the preset is chosen. */
  changes: OptionChange[];
  /** Recognises the preset from the current INI values. */
  matches: (values: ConfigValues) => boolean;
}

const get = (values: ConfigValues, section: string, key: string) =>
  (values[section]?.[key] ?? AUTO).toLowerCase();

const change = (section: string, key: string, value: string): OptionChange => ({
  section,
  key,
  value,
});

/**
 * `[FSR] Fsr4GpuSupport` for the INT8 model (OptiScaler 10+: 0 none, 1 FP8,
 * 2 INT8, 3 INT8-2, 4 INT8 Lite). Mirrors FSR4_DECK_MODELS["int8"] in constants.py.
 */
export const FSR4_INT8_SUPPORT = "2";

/**
 * OptiScaler 10 renamed the FidelityFX backend from `fsr31`/`fsr31_12` to
 * `ffx`/`ffx_12` and still reads the old names (CodeToUpscalerFfx), so an ini
 * the overlay saved and one written by an older version of this plugin must
 * both match. On DX12, `fsr31` is `ffx`.
 */
const BACKEND_ALIASES: Record<string, string> = { fsr31: "ffx", fsr31_12: "ffx_12" };
export function sameBackend(actual: string, expected: string): boolean {
  const norm = (code: string) => BACKEND_ALIASES[code] ?? code;
  return norm(actual) === norm(expected);
}

/**
 * Whether the ini forces an INT8 FSR 4 model: Fsr4GpuSupport 2–4, or the 0.9.x
 * flag OptiScaler 10 still honours when it finds it.
 */
function forcesInt8(values: ConfigValues): boolean {
  const support = get(values, "FSR", "Fsr4GpuSupport");
  return ["2", "3", "4"].includes(support) || get(values, "FSR", "Fsr4ForceEnableInt8") === "true";
}

// -- Upscaler ---------------------------------------------------------------

/** Sets the same backend for every graphics API so the game gets it whichever it uses. */
function upscalerPreset(
  id: string,
  label: string,
  description: string,
  dx12: string,
  dx11: string,
  vulkan: string,
  fsr4Update?: boolean,
  int8?: boolean
): Preset {
  const changes = [
    change("Upscalers", "Dx12Upscaler", dx12),
    change("Upscalers", "Dx11Upscaler", dx11),
    change("Upscalers", "VulkanUpscaler", vulkan),
  ];
  if (fsr4Update !== undefined) {
    // OptiScaler 10 dropped Fsr4Update: FSR 4 is used wherever the GPU (or
    // Fsr4GpuSupport) allows it, so UpscalerIndex alone picks the generation
    // the FidelityFX backend runs. Its "auto" is FSR 4 on RDNA 4, FSR 3 else.
    changes.push(change("FSR", "UpscalerIndex", fsr4Update ? "0" : "1"));
  }
  // Only the presets that make a claim about FSR 4 say anything about the INT8
  // override. XeSS and DLSS have no stake in it, and writing it there would be
  // clearing a setting on the way past — the one thing that makes FSR 4
  // reachable on a Deck that does not have it natively. In 10.0 the override
  // is Fsr4GpuSupport (2 = INT8), which replaced Fsr4ForceEnableInt8.
  if (int8 !== undefined) {
    changes.push(change("FSR", "Fsr4GpuSupport", int8 ? FSR4_INT8_SUPPORT : AUTO));
    // A Deck preset's model would otherwise outlive it: the ini would still
    // match that preset and OptiScaler would keep running its model.
    if (!int8) changes.push(change("FSR", "Fsr4Model", AUTO));
  }
  return {
    id,
    label,
    description,
    changes,
    matches: (values) => {
      if (!sameBackend(get(values, "Upscalers", "Dx12Upscaler"), dx12)) return false;
      if (fsr4Update === undefined) return true;
      // A preset that writes the override off is not the one in force while it
      // is on: the INT8 route cannot be described by any other preset's flag.
      if (int8 === false && forcesInt8(values)) return false;
      const index = get(values, "FSR", "UpscalerIndex");
      return fsr4Update ? index === "0" : index !== "0";
    },
  };
}

/** Steam Deck preset id -> the model name the backend's set_fsr4_build takes. */
export const DECK_FSR4_PRESETS: Record<string, string> = {
  "fsr4-lite": "lite",
  "fsr4-rdna2": "rdna2",
};

export function isDeckFsr4Preset(id: string | null | undefined): boolean {
  return Boolean(id) && String(id) in DECK_FSR4_PRESETS;
}

/**
 * A Steam Deck FSR 4 preset: FidelityFX backend, FSR 4, and one model of the
 * bundled upscaler. `model` is [FSR] Fsr4Model (2 INT8 RDNA2, 3 INT8 Lite) and
 * `support` the Fsr4GpuSupport that allows it (3 INT8-2, 4 INT8 Lite).
 */
function deckPreset(id: string, label: string, description: string, model: string, support: string): Preset {
  return {
    id,
    label,
    description,
    changes: [
      change("Upscalers", "Dx12Upscaler", "ffx"),
      change("Upscalers", "Dx11Upscaler", "ffx_12"),
      change("Upscalers", "VulkanUpscaler", "ffx_12"),
      change("FSR", "Fsr4GpuSupport", support),
      change("FSR", "Fsr4Model", model),
      change("FSR", "UpscalerIndex", "0"),
      change("FSR", "Fsr4Preset", AUTO),
    ],
    matches: (values) =>
      sameBackend(get(values, "Upscalers", "Dx12Upscaler"), "ffx") &&
      get(values, "FSR", "Fsr4Model") === model &&
      get(values, "FSR", "UpscalerIndex") === "0",
  };
}

export const UPSCALER_PRESETS: Preset[] = [
  {
    id: "auto",
    label: "Auto (leave the game alone)",
    description: "OptiScaler picks its own default for each API.",
    changes: [
      change("Upscalers", "Dx12Upscaler", AUTO),
      change("Upscalers", "Dx11Upscaler", AUTO),
      change("Upscalers", "VulkanUpscaler", AUTO),
      change("FSR", "Fsr4GpuSupport", AUTO),
      change("FSR", "Fsr4Model", AUTO),
      change("FSR", "UpscalerIndex", AUTO),
    ],
    matches: (values) => isAuto(get(values, "Upscalers", "Dx12Upscaler")),
  },
  // The Steam Deck presets. Both run the FidelityFX 4.1.2 upscaler bundled with
  // OptiScaler 10 and pick one of its models; installer.enable_fsr4_deck owns
  // the atomic DLL/settings write (it also puts the bundled DLL back over a
  // community build), and onEnableFsr4 applies it. These lists document the
  // presets for matching and validation.
  deckPreset(
    "fsr4-lite",
    "FSR 4 Lite — Steam Deck",
    "AMD's INT8 Lite model, the one AMD assigns to the Deck's APU: lightest FSR 4. Applies on the next launch.",
    "3", "4"
  ),
  deckPreset(
    "fsr4-rdna2",
    "FSR 4 RDNA2 — Steam Deck",
    "AMD's INT8 model for RDNA 2: better image than Lite, costs more GPU time on the Deck. Applies on the next launch.",
    "2", "3"
  ),
  upscalerPreset(
    "fsr4",
    "FSR 3.X/4",
    "OptiScaler's FidelityFX backend with FSR 4 turned on. Needs an RDNA 3 or RDNA 4 GPU.",
    "ffx", "ffx_12", "ffx_12", true, false
  ),
  upscalerPreset(
    "fsr31",
    "FSR 3.X",
    "The same backend running FSR 3.1. Works on any GPU — the safe choice on a Steam Deck.",
    "ffx", "fsr31", "ffx", false, false
  ),
  upscalerPreset(
    "fsr22",
    "FSR 2.2.1",
    "Older FSR, most compatible.",
    "fsr22", "fsr22", "fsr22"
  ),
  upscalerPreset(
    "xess",
    "XeSS",
    "Intel's upscaler. Often the best image quality on AMD hardware.",
    "xess", "xess_12", "xess"
  ),
  upscalerPreset(
    "dlss",
    "DLSS",
    "Nvidia only — needs a real DLSS-capable GPU.",
    "dlss", "dlss", "dlss"
  ),
];

// -- Frame generation -------------------------------------------------------

function fgPreset(
  id: string,
  label: string,
  description: string,
  input: string,
  output: string
): Preset {
  return {
    id,
    label,
    description,
    changes: [
      change("FrameGen", "FGInput", input),
      change("FrameGen", "FGOutput", output),
    ],
    matches: (values) =>
      get(values, "FrameGen", "FGInput") === input &&
      get(values, "FrameGen", "FGOutput") === output,
  };
}

// Each preset is an FG Input and an FG Output together, and is named after the
// pair the way OptiScaler's own overlay names them, so that what is picked here
// is recognisable in the in-game FG Input / FG Output combos.
export const FG_PRESETS: Preset[] = [
  fgPreset(
    "fsrfg",
    "FSR FG",
    "FG Input “FSR 3.1 FG” into FG Output “FSR FG”. The most broadly compatible pair.",
    "fsrfg", "fsrfg"
  ),
  fgPreset(
    "xefg",
    "XeFG",
    "FG Input “FSR 3.1 FG” into FG Output “XeFG”. Supports 3X and 4X as well as 2X.",
    "fsrfg", "xefg"
  ),
  fgPreset(
    "nukems",
    "FSR3-FG via Nukem's",
    "FG Input “Nukem's DLSSG”. Uses the game's own DLSS-FG path — only for games that have it.",
    "nukems", "nukems"
  ),
  fgPreset(
    "dlssg",
    "DLSSG via Streamline",
    "FG Input “DLSSG via Streamline” into FG Output “FSR FG”. Only for games built on Streamline v2.",
    "dlssg", "fsrfg"
  ),
];

// -- The FFX frame generator ------------------------------------------------

/**
 * Which FidelityFX frame generator the FSR FG output runs.
 *
 * OptiScaler's overlay calls this "FFX FG" and changes it with a button
 * labelled "Change FG": it writes the index into its config and raises two
 * flags that make the FG context rebuild, which is the one part of frame
 * generation that genuinely does change mid-game. The list is not fixed — the
 * FFX SDK reports what it can offer to each game — so a running game is a
 * better source for it than the shipped INI, and `LiveStatus.ffx_fg_versions`
 * is that answer when there is one.
 */
export const FFX_FG_SECTION = "FSR";
export const FFX_FG_KEY = "FGIndex";
export const FFX_FG_ID = `${FFX_FG_SECTION}.${FFX_FG_KEY}`;

/**
 * Whether the FFX generator is the one in use. Nukem's and XeFG are other
 * implementations entirely and take no notice of this index; "auto" is included
 * because OptiScaler resolves it to FSR FG in the common case, and a running
 * game settles the question by reporting a version list or not.
 */
export function usesFfxFrameGen(values: ConfigValues): boolean {
  const output = get(values, "FrameGen", "FGOutput");
  return output === "fsrfg" || isAuto(output);
}

export function ffxFgChanges(index: string): OptionChange[] {
  return [change(FFX_FG_SECTION, FFX_FG_KEY, index)];
}

// -- The FFX upscaler version -----------------------------------------------

/**
 * Which version of FSR the FidelityFX backend runs.
 *
 * A different question from which backend runs, and the overlay asks both:
 * "Upscalers" picks fsr31 / xess / dlss, and the "FFX Upscaler" combo under
 * "FFX Settings" picks 4.1.1 / 3.1.5 / 2.3.4 within it. Only the FidelityFX
 * backend has versions to choose between — every other upscaler ignores the
 * index. The list is the reference INI's, named after the FidelityFX library
 * in the game folder for its newest entry; the running game's own list lives
 * in OptiScaler's State, which the plugin does not read.
 *
 * OptiScaler changes it with the same rebuild the upscaler switch uses, so it
 * applies without a restart wherever an upscaler switch would.
 */
export const FFX_UPSCALER_SECTION = "FSR";
export const FFX_UPSCALER_KEY = "UpscalerIndex";
export const FFX_UPSCALER_ID = `${FFX_UPSCALER_SECTION}.${FFX_UPSCALER_KEY}`;

/** The backend ids that run FidelityFX upscaling, and so have a version. */
export const FFX_BACKENDS = ["ffx", "ffx_12", "fsr31", "fsr31_12"];

export function isFfxBackend(code: string | null | undefined): boolean {
  return Boolean(code) && FFX_BACKENDS.includes(String(code).toLowerCase());
}

/**
 * Whether the FSR version is worth offering: the ini selects the FidelityFX
 * backend for some API, or "auto", which OptiScaler resolves to it on most of
 * the hardware this plugin runs on.
 */
export function usesFfxUpscaler(values: ConfigValues): boolean {
  const dx12 = get(values, "Upscalers", "Dx12Upscaler");
  return isFfxBackend(dx12) || isAuto(dx12);
}

/** Whether a FidelityFX version name — "4.1.1 *", "3.1.5" — is an FSR 4 one. */
export function isFsr4Version(name: string | null | undefined): boolean {
  const major = Number.parseInt(String(name ?? "").trim(), 10);
  return Number.isFinite(major) && major >= 4;
}

/**
 * Whether FSR 4 on this device only runs through the forced INT8 model.
 *
 * `experimental` is RDNA 2, which OptiScaler reaches through `Fsr4ForceEnableInt8`
 * rather than through its own GPU checks; `unsupported` is everything AMD does
 * not cover at all. Both are the devices the release notes warn about below.
 */
export function needsForcedInt8(gpu: GpuInfo | null | undefined): boolean {
  return gpu?.fsr4 === "experimental" || gpu?.fsr4 === "unsupported";
}

/**
 * Whether the FidelityFX upscaler in the folder is new enough for that override.
 *
 * This is not the same question as the GPU's, and it is the one that changes when
 * somebody swaps in a different build from the FSR 4 panel. OptiScaler's menu
 * offers its FSR 3.X/4 entry off `Fsr4ForceEnableInt8` only when the local
 * upscaler is 4.1.1 or newer (menu_common.cpp), so a 4.0.2 build — the one the
 * OptiScaler Client points RDNA 2 users at — is reached through `Fsr4Update`
 * instead, and the INT8 preset would do nothing at all with it in place.
 *
 * An unreadable version reads as yes: the file in an OptiScaler install is the
 * released 4.1.1 SDK unless somebody changed it, and the alternative is telling
 * every user of the bundled build to stop using the route that works for them.
 */
export function supportsInt8Override(ffx?: { version?: string | null } | null): boolean {
  const parts = String(ffx?.version ?? "").split(".");
  const major = Number.parseInt(parts[0] ?? "", 10);
  if (!Number.isFinite(major)) return true;
  const minor = Number.parseInt(parts[1] ?? "0", 10);
  return major > 4 || (major === 4 && (Number.isFinite(minor) ? minor : 0) >= 1);
}

/**
 * Pick a FidelityFX upscaler version, and make it reachable.
 *
 * Asking for FSR 4 is not enough on its own. OptiScaler only reaches it when
 * `fsr4Possible` holds — `Fsr4Update`, or an RDNA 4 GPU, or the INT8 override
 * (menu_common.cpp) — so asking for an FSR 4 version from the FSR 3.X backend
 * would otherwise fall back to FSR 3 with nothing said about it. That is the
 * "(Potential FSR3 fallback)" the overlay prints.
 *
 * `Fsr4Update` is only the right lever where OptiScaler's own GPU checks allow
 * it, which is RDNA 3 and up. Where the INT8 override is what reaches FSR 4, it
 * is the wrong one: v0.9.4's notes say setting it on an unsupported GPU forces
 * FP8 and OptiScaler answers with its internal FSR 3 fallback, and the
 * maintainer said the same thing on the bug tracker, pointing at the override as
 * the option such a device needs. So `int8Route` — the device and the upscaler
 * build together, as `BasicPanel` works it out — turns this write off, and the
 * caller says what to do instead.
 *
 * Note that the build is half of that condition: a 4.0.2 upscaler is below the
 * 4.1.1 the override needs, so on the same device the upgrade path is the one
 * that works and this write is the right answer again.
 *
 * The reverse is deliberately not done: choosing an older version does not turn
 * it off. `Fsr4Update` is the hook that makes FSR 4 *available*, not a request
 * for it, and switching it off would be undoing a setting nobody asked about.
 */
export function ffxUpscalerChanges(
  index: string, version?: string | null, int8Route = false
): OptionChange[] {
  // OptiScaler 10 has no Fsr4Update: picking an FSR 4 version is enough on a
  // GPU it supports, and the INT8 route is Fsr4GpuSupport, which the Steam
  // Deck preset owns. The parameters stay so callers keep their meaning.
  void version;
  void int8Route;
  return [change(FFX_UPSCALER_SECTION, FFX_UPSCALER_KEY, index)];
}

/** The multiplier control only does anything on the XeSS FG output. */
export const MULTIPLIER_SECTION = "XeFG";
export const MULTIPLIER_KEY = "InterpolationCount";

export function frameGenEnabled(values: ConfigValues): boolean {
  return get(values, "FrameGen", "Enabled") === "true";
}

export function activeFgPreset(values: ConfigValues): Preset | undefined {
  return FG_PRESETS.find((preset) => preset.matches(values));
}

/**
 * The upscaler presets worth offering on this GPU.
 *
 * DLSS needs a real Nvidia GPU and the Steam Deck FSR 4 presets the INT8 route;
 * either stays listed while it is what the ini holds, so the selection can
 * still be read, and DLSS when the GPU is unknown.
 */
export function upscalerChoicesFor(gpu: GpuInfo | null | undefined, active: Preset | undefined): Preset[] {
  return UPSCALER_PRESETS.filter(
    (preset) =>
      (preset.id !== "dlss" || active?.id === "dlss" || !gpu?.vendor || gpu.vendor === "nvidia") &&
      (!isDeckFsr4Preset(preset.id) || needsForcedInt8(gpu) || active?.id === preset.id)
  );
}

export function activeUpscalerPreset(values: ConfigValues): Preset | undefined {
  return UPSCALER_PRESETS.find((preset) => preset.matches(values));
}

export function supportsMultiplier(values: ConfigValues): boolean {
  return get(values, "FrameGen", "FGOutput") === "xefg";
}

export interface MultiplierChoices {
  options: { data: string; label: string }[];
  /** The choice in effect (always one of `options` when XeFG's maximum is known). */
  selected: string;
  /** The highest multiplier XeFG reported, as a label ("2X"), when it cuts the list. */
  limitLabel: string | null;
  /** What picking one of `options` writes. */
  changes: (value: string) => OptionChange[];
  /** The label of one of `options`. */
  describe: (value: string) => string;
}

export const DYNAMIC_MFG_KEY = "DynamicMFG";
/** A Dynamic MFG choice: `dynamic:<the most interpolated frames it may use>`. */
const DYNAMIC = "dynamic:";

/**
 * The frame multiplier's choices on this GPU, and which is in effect.
 *
 * XeFG reports how many frames it can generate per real one (`xefgMax`, read
 * from OptiScaler.log: 1 on a Steam Deck, so 2X at most). OptiScaler's menu
 * offers no step above it (0 counts as 1) and runs a higher InterpolationCount
 * as that maximum, so the list stops there too and a higher count shows as
 * the one in effect. Not known yet (XeFG never ran here): every step.
 *
 * Dynamic MFG ([XeFG] DynamicMFG, with `dynamicOption`) is OptiScaler's
 * checkbox next to its Frame Gen slider: the multiplier follows the frame
 * rate, up to the slider's step, and at 2X it turns frame generation on and
 * off. Here each step comes once more as "Dynamic: up to ..." (on a Deck the
 * one "Dynamic: FG on/off"); not offered when XeFG reports 0, as in the menu.
 * A pick writes both keys, so a fixed step also ends Dynamic MFG wherever it
 * was set.
 */
export function multiplierChoices(
  option: OptionMeta,
  values: ConfigValues,
  xefgMax: number | null | undefined,
  dynamicOption?: OptionMeta
): MultiplierChoices {
  const steps = option.options ?? [];
  const limit = xefgMax == null ? Number.POSITIVE_INFINITY : Math.max(xefgMax, 1);
  const within = steps.filter((value) => Number(value) <= limit);
  const offered = within.length > 0 ? within : steps.slice(0, 1);
  const raw = effectiveValue(values, option);
  const count = Number(raw);
  let selected = raw;
  if (Number.isFinite(limit) && offered.length > 0) {
    const top = offered[offered.length - 1];
    selected = Number.isFinite(count) && count >= 1 ? (count > Number(top) ? top : raw) : offered[0];
    if (!offered.includes(selected)) selected = offered[0];
  }

  const withDynamic = Boolean(dynamicOption) && xefgMax !== 0;
  const dynamicOn = Boolean(dynamicOption) && effectiveValue(values, dynamicOption!).toLowerCase() === "true";
  const dynamicLabel = (value: string) =>
    value === "1" ? "Dynamic: FG on/off" : `Dynamic: up to ${labelFor(option, value)}`;
  const options = offered.map((value) => ({ data: value, label: labelFor(option, value) }));
  if (withDynamic) {
    options.push(...offered.map((value) => ({ data: `${DYNAMIC}${value}`, label: dynamicLabel(value) })));
  }
  if (withDynamic && dynamicOn) selected = `${DYNAMIC}${selected}`;

  const labels = new Map(options.map((choice) => [choice.data, choice.label]));
  return {
    options,
    selected,
    limitLabel: offered.length < steps.length && offered.length > 0
      ? labelFor(option, offered[offered.length - 1])
      : null,
    changes: (value) => {
      const dynamic = value.startsWith(DYNAMIC);
      const picked = dynamic ? value.slice(DYNAMIC.length) : value;
      const out = [change(MULTIPLIER_SECTION, MULTIPLIER_KEY, picked)];
      if (dynamicOption) out.push(change(MULTIPLIER_SECTION, DYNAMIC_MFG_KEY, dynamic ? "true" : "false"));
      return out;
    },
    describe: (value) =>
      labels.get(value) ?? (value.startsWith(DYNAMIC) ? dynamicLabel(value.slice(DYNAMIC.length)) : labelFor(option, value)),
  };
}

// -- Low latency output -----------------------------------------------------

/**
 * What OptiScaler translates the game's low latency (Reflex, AntiLag 2, XeLL)
 * into: [fakenvapi] LowLatencyOutput, a LowLatencyMode number. Config.cpp takes
 * only the numbers above Auto (1); 0, 1 and "auto" are all Auto, which on a
 * Steam Deck (vkd3d-proton and DXVK, no Reflex) is LatencyFleX 2 where the
 * bundled OptiScaler has it.
 */
export const LOW_LATENCY_SECTION = "fakenvapi";
export const LOW_LATENCY_KEY = "LowLatencyOutput";

/** OptiScaler's own names for its outputs (menu_common.cpp lowLatencyOutput). */
const LOW_LATENCY_LABELS: Record<string, string> = {
  LatencyFlex: "LatencyFlex",
  LatencyFlex1: "LatencyFleX 1",
  LatencyFlex2: "LatencyFleX 2",
  AntiLag2: "FSR Anti-Lag 2.0",
  AntiLagVk: "AntiLag Vk",
  XeLL: "XeLL",
  Reflex: "Reflex",
  FpsLimiter: "FPS Limiter (FPS only)",
};

/** Which GPUs each output runs on (InputCommon::output_unavailable); others run anywhere. */
const LOW_LATENCY_VENDOR: Record<string, string> = { Reflex: "nvidia", AntiLag2: "amd", XeLL: "intel" };

export interface LowLatencyChoices {
  options: { data: string; label: string }[];
  /** The output in effect: AUTO, or one of OptiScaler's numbers. */
  selected: string;
  describe: (value: string) => string;
  changes: (value: string) => OptionChange[];
}

/**
 * The low latency outputs worth offering on this GPU, from the bundled
 * OptiScaler's own list. An output for another vendor's GPU, and AntiLag's
 * Vulkan twin (OptiScaler turns AntiLag 2 into it on Vulkan by itself), stay
 * out unless they are what is set, so the selection can still be read.
 */
export function lowLatencyChoices(
  values: ConfigValues,
  outputs: { value: string; name: string }[] | null | undefined,
  gpu: GpuInfo | null | undefined
): LowLatencyChoices {
  const raw = (values[LOW_LATENCY_SECTION]?.[LOW_LATENCY_KEY] ?? AUTO).trim();
  const selected = isAuto(raw) || raw === "0" || raw === "1" ? AUTO : raw;
  const vendor = gpu?.vendor?.toLowerCase();
  const offered = (outputs ?? []).filter(({ value, name }) =>
    value === selected ||
    (name !== "AntiLagVk" && (!vendor || !LOW_LATENCY_VENDOR[name] || LOW_LATENCY_VENDOR[name] === vendor)));
  const names = new Map((outputs ?? []).map(({ value, name }) => [value, LOW_LATENCY_LABELS[name] ?? name]));
  const describe = (value: string) =>
    value === AUTO ? "Auto" : names.get(value) ?? `${value} (not in this OptiScaler)`;
  return {
    options: [{ data: AUTO, label: "Auto" }, ...offered.map(({ value }) => ({ data: value, label: describe(value) }))],
    selected,
    describe,
    changes: (value) => [change(LOW_LATENCY_SECTION, LOW_LATENCY_KEY, value)],
  };
}

/**
 * Turning frame generation on has to pick an input and an output too, or
 * OptiScaler comes up with FG "enabled" but doing nothing.
 */
export function enableFrameGenChanges(values: ConfigValues): OptionChange[] {
  const changes = [change("FrameGen", "Enabled", "true")];
  if (!activeFgPreset(values)) {
    changes.push(...FG_PRESETS[0].changes);
  }
  return changes;
}

export function disableFrameGenChanges(): OptionChange[] {
  return [change("FrameGen", "Enabled", "false")];
}

/**
 * Turn frame generation on with a named input and output pair.
 *
 * Automatic mode uses this instead of the preset list: the wiki names the pair
 * the game can actually feed, which is a stronger statement than any default
 * this plugin could pick, and it can be a combination no preset covers.
 */
export function enableFrameGenWith(input: string, output: string): OptionChange[] {
  return [
    change("FrameGen", "Enabled", "true"),
    change("FrameGen", "FGInput", input),
    change("FrameGen", "FGOutput", output),
  ];
}
