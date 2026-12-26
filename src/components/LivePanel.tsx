import { ButtonItem, Field, PanelSection, PanelSectionRow } from "@decky/ui";
import { useState } from "react";
import { getLiveLog, installLive } from "../api";
import type { LiveStatus } from "../types";
import { Mono, Notice } from "./Common";

interface Props {
  targetDir: string;
  status: LiveStatus | null;
  onChanged: () => Promise<void> | void;
}

/**
 * Status and repair for the in-game live-control plugin.
 *
 * OptiScaler reads its config once, at startup. The plugin shipped here is an
 * .asi that OptiScaler loads into the game, letting frame generation and the
 * upscaler change while playing instead of on the next launch.
 */


export function LivePanel({ targetDir, status, onChanged }: Props) {
  const [busy, setBusy] = useState(false);
  const [log, setLog] = useState<string[] | null>(null);
  const [installError, setInstallError] = useState<string | null>(null);

  if (!status) return null;

  // Each of these is a different failure with a different fix, and the whole
  // point of reporting them separately is that "not connected" on its own tells
  // the user nothing about what to do next.
  const chain = status.attached ? null : !status.asi_available ? (
    <Notice tone="warn" title="Not included in this build">
      This copy of the plugin was packaged without the live-control module, so every setting
      needs a game restart.
    </Notice>
  ) : !status.asi_installed ? (
    <Notice tone="info" title="Not installed for this game">
      Add it below to change frame generation and the upscaler without restarting.
    </Notice>
  ) : status.load_enabled === false ? (
    <Notice tone="warn" title="OptiScaler is not set to load plugins">
      <b>LoadAsiPlugins</b> is off in OptiScaler.ini, and it defaults to off — so the plugin
      is installed but never loaded. Use <b>Add live control</b> below to switch it on.
    </Notice>
  ) : status.loaded_by_optiscaler === false ? (
    <Notice tone="warn" title="OptiScaler did not load it">
      OptiScaler searched its plugins folder this run and did not load the module. Check that
      it is still in <Mono>OptiScaler/plugins/</Mono>, and that OptiScaler.ini sets no other
      <b>[Plugins] Path</b> (Diagnostics says).
    </Notice>
  ) : null;

  const body = chain ? (
    chain
  ) : status.ready ? (
    <Notice tone="success" title="Connected to the running game">
      Frame generation on/off, extended HUD fix, debug view, depth copy, the XeFG multiplier and
      Dynamic MFG, sharpness and the sharpener (OptiSharpen, its model and texture boost), the FPS overlay
      {status.can_reinit ? " and the FSR version" : ""} apply immediately.
      Switching the upscaler or the frame generator is done in OptiScaler&apos;s own overlay
      (<b>OptiScaler menu</b>); here it applies at the next launch.
    </Notice>
  ) : status.attached ? (
    <Notice tone="info" title="Loaded, looking for OptiScaler's settings">
      The in-game plugin is running and checking OptiScaler&apos;s settings in memory. This takes
      a second or two; if it stays here, the game is running another OptiScaler build than this
      plugin was built for.
    </Notice>
  ) : status.state === "failed" ? (
    <Notice tone="warn" title="Loaded, but could not attach">
      {status.error || "It could not locate OptiScaler's settings in memory."} This usually
      means the game is running a different OptiScaler build than the one bundled here.
      Everything still works through a restart.
    </Notice>
  ) : (
    <Notice tone="info" title="Installed, waiting for the game">
      It reports in a few seconds after the game starts.
      {status.state !== "absent" ? ` Last state: ${status.state}.` : ""}
      {status.loaded_by_optiscaler ? " OptiScaler's log says it was loaded." : ""}
    </Notice>
  );

  return (
    <PanelSection title="Live in-game control">
      <PanelSectionRow>{body}</PanelSectionRow>

      {/* The plugin derives its own folder from where OptiScaler loaded it. If
          that ever disagrees with the folder being managed, it is writing where
          nothing is reading — which is exactly how it failed silently before. */}
      {status.dir_matches === false ? (
        <PanelSectionRow>
          <Notice tone="warn" title="Reporting from a different folder">
            The in-game plugin is writing to <Mono>{status.dir}</Mono>, which is not this
            game's OptiScaler folder. Reinstall live control below.
          </Notice>
        </PanelSectionRow>
      ) : null}

      {/* The plugin ships an ASI; each game holds its own copy of it, taken at
          set-up time. Updating the plugin does not update those, so a game can
          be attached and answering while missing everything added since — which
          reads as the new feature not existing rather than as an old plugin.
          The copy is deliberately not offered while the game is running: the
          DLL is mapped into it, and truncating a mapped file is how you take
          the game down with you. */}
      {status.asi_current === false ? (
        <PanelSectionRow>
          <Notice tone="warn" title="The in-game plugin is out of date">
            This game has an older build of the live-control plugin than the one shipped here.
            It still works, but anything added since is missing — including the rendered frame
            rate and the FSR version list.
            {status.attached
              ? " Close the game, then reinstall live control here."
              : " Reinstall live control below."}
          </Notice>
        </PanelSectionRow>
      ) : null}

      {status.asi_available && !status.attached ? (
        <PanelSectionRow>
          <ButtonItem
            layout="below"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              setInstallError(null);
              try {
                const result = await installLive(targetDir);
                if (!result.ok) setInstallError(result.error ?? "the backend gave no reason");
                await onChanged();
              } catch (exc) {
                setInstallError(String(exc));
              } finally {
                setBusy(false);
              }
            }}
          >
            {status.asi_installed ? "Reinstall live control" : "Add live control"}
          </ButtonItem>
        </PanelSectionRow>
      ) : null}

      {installError ? (
        <PanelSectionRow>
          <Notice tone="error" title="Could not add live control">
            {installError}
          </Notice>
        </PanelSectionRow>
      ) : null}

      {status.asi_installed ? (
        <PanelSectionRow>
          <ButtonItem
            layout="below"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                setLog((await getLiveLog(targetDir, 30)).lines);
              } finally {
                setBusy(false);
              }
            }}
          >
            {log ? "Refresh diagnostics" : "Show diagnostics"}
          </ButtonItem>
        </PanelSectionRow>
      ) : null}

      {log ? (
        <PanelSectionRow>
          <Field label="Plugin log" bottomSeparator="none">
            <div style={{ fontSize: "11px", opacity: 0.8, maxHeight: "160px", overflowY: "auto" }}>
              {log.length === 0 ? (
                <div>No log yet — it is written the first time the game runs.</div>
              ) : (
                log.map((line, index) => <div key={index}>{line}</div>)
              )}
            </div>
          </Field>
        </PanelSectionRow>
      ) : null}
    </PanelSection>
  );
}
