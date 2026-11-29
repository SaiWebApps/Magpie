import { useEffect, useRef, useState } from "react";
import { Button, Dialog, Heading, Modal, ModalOverlay, Switch } from "react-aria-components";
import {
  api, openInBrowser, pickFolder, reveal, SERVER, setStartAtLogin, startAtLogin,
  type Account, type Folder, type IBroadcastState, type Settings,
} from "./api";

type Props = {
  open: boolean;
  section: "top" | "youtube";
  onClose: () => void;
  account: Account;
  folders: Folder[];
  onFolders: (folders: Folder[]) => void;
  onConnect: () => void;
  onDisconnected: (state: IBroadcastState) => void;
  onSettings: (settings: Settings) => void;
  onFail: (e: unknown) => void;
  onNotice: (text: string) => void;
};

export default function SettingsDialog(props: Props) {
  const { open, onClose } = props;
  return (
    <ModalOverlay isOpen={open} onOpenChange={(o) => !o && onClose()} isDismissable className="overlay">
      <Modal className="sheet settings-sheet">
        <Dialog aria-label="Settings" className="sheet-dialog">
          <SettingsBody {...props} />
        </Dialog>
      </Modal>
    </ModalOverlay>
  );
}

function SettingsBody({ section, onClose, account, folders, onFolders, onConnect, onDisconnected, onSettings, onFail, onNotice }: Props) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [login, setLogin] = useState<boolean | null>(null);
  const [rows, setRows] = useState<[string, string][]>([]);
  const youtube = useRef<HTMLElement>(null);

  useEffect(() => {
    api.settings().then((s) => { setSettings(s); setRows(Object.entries(s.album_aliases)); }).catch(onFail);
    startAtLogin().then(setLogin).catch(() => setLogin(null));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (settings && section === "youtube") youtube.current?.scrollIntoView({ block: "start" });
  }, [settings, section]);

  const save = async (changes: Partial<Settings>) => {
    try {
      const next = await api.saveSettings(changes);
      setSettings(next);
      onSettings(next);
    } catch (e) { onFail(e); }
  };
  const saveRows = (next: [string, string][]) => {
    setRows(next);
    save({ album_aliases: Object.fromEntries(next.filter(([k, v]) => k.trim() && v.trim())) });
  };

  const folderCall = async (run: () => Promise<{ folders: Folder[] }>) => {
    try { onFolders((await run()).folders); } catch (e) { onFail(e); }
  };
  const addFolder = async () => {
    const path = await pickFolder("Add a Folder");
    if (path) folderCall(() => api.addFolder(path));
  };
  const locate = async (folder: Folder) => {
    const path = await pickFolder(`Where is “${folder.name}” now?`);
    if (!path) return;
    try {
      await api.addFolder(path);
      if (folder.audio_default) await api.setDefault("audio", path);
      if (folder.video_default) await api.setDefault("video", path);
      onFolders((await api.removeFolder(folder.path)).folders);
    } catch (e) { onFail(e); }
  };

  return (
    <>
      <div className="sheet-head">
        <Heading slot="title">Settings</Heading>
        <Button className="btn" onPress={onClose}>Done</Button>
      </div>
      {!settings ? <div className="empty"><span className="spin" aria-hidden /></div> : (
        <div className="settings">
          <section>
            <h3>iBroadcast</h3>
            <div className="line">
              <span>{account === "connected" ? "Connected" : account === "needs_permission" ? "Needs permission" : "Not connected"}</span>
              <span className="grow" />
              {account !== "connected" && (
                <Button className="btn primary" onPress={onConnect}>{account === "needs_permission" ? "Allow…" : "Connect…"}</Button>
              )}
              {account !== "not_connected" && (
                <Button className="btn" onPress={async () => {
                  try { onDisconnected(await api.disconnect()); onNotice("Disconnected from iBroadcast"); } catch (e) { onFail(e); }
                }}>Disconnect</Button>
              )}
            </div>
            <Switch className="switch" isSelected={settings.ibroadcast_upload} onChange={(on) => save({ ibroadcast_upload: on })}>
              <span className="track" />Back up new songs
            </Switch>
            <Switch className="switch" isSelected={settings.show_track_numbers} onChange={(on) => save({ show_track_numbers: on })}>
              <span className="track" />Show track-number mismatches
            </Switch>
          </section>

          <section>
            <h3>Folders</h3>
            <div className="folders">
              {folders.map((f, i) => (
                <div key={f.path} className={`folder-row${f.exists ? "" : " gone"}`}>
                  <span className="dot" style={{ background: placeColor(i) }} />
                  <span className="folder-name" title={f.display}>{f.name}</span>
                  {!f.exists && <span className="crit-text">Not found</span>}
                  <span className="grow" />
                  <Button className={`tag${f.audio_default ? " on" : ""}`} isDisabled={!f.exists}
                    onPress={() => !f.audio_default && folderCall(() => api.setDefault("audio", f.path))}>Audio</Button>
                  <Button className={`tag${f.video_default ? " on" : ""}`} isDisabled={!f.exists}
                    onPress={() => !f.video_default && folderCall(() => api.setDefault("video", f.path))}>Video</Button>
                  {f.exists
                    ? <Button className="link" onPress={() => reveal(f.path)}>Show</Button>
                    : <Button className="link" onPress={() => locate(f)}>Locate…</Button>}
                  <Button className="link" isDisabled={f.audio_default || f.video_default}
                    onPress={() => folderCall(() => api.removeFolder(f.path))}>Remove</Button>
                </div>
              ))}
            </div>
            <Button className="btn" onPress={addFolder}>Add Folder…</Button>
          </section>

          <section>
            <h3>Names</h3>
            <h4>Album shortcuts</h4>
            <div className="aliases">
              {rows.map(([k, v], i) => (
                <div key={i} className="alias-row">
                  <input aria-label="Starts with" value={k} onChange={(e) => { const n = [...rows]; n[i] = [e.currentTarget.value, v]; setRows(n); }} onBlur={() => saveRows(rows)} />
                  <span className="muted">→</span>
                  <input aria-label="Album" value={v} onChange={(e) => { const n = [...rows]; n[i] = [k, e.currentTarget.value]; setRows(n); }} onBlur={() => saveRows(rows)} />
                  <Button className="link" onPress={() => saveRows(rows.filter((_, j) => j !== i))}>Remove</Button>
                </div>
              ))}
              <Button className="btn" onPress={() => setRows([...rows, ["", ""]])}>Add Shortcut</Button>
            </div>
          </section>

          {login !== null && (
            <section>
              <h3>Magpie</h3>
              <Switch className="switch" isSelected={login} onChange={async (on) => { await setStartAtLogin(on); setLogin(on); }}>
                <span className="track" />Open at login
              </Switch>
            </section>
          )}

          <section ref={youtube}>
            <h3>Stash buttons on YouTube</h3>
            <div className="line">
              <Button className="btn" onPress={() => openInBrowser("https://www.tampermonkey.net/")}>Get Tampermonkey</Button>
              <Button className="btn primary" onPress={() => openInBrowser(`${SERVER}/magpie.user.js`)}>Add Stash Buttons</Button>
            </div>
          </section>
        </div>
      )}
    </>
  );
}

/** Folders take categorical slots 1–4 in their list order, never cycled
 * (past the fourth a folder is gray). */
export function placeColor(index: number): string {
  return index >= 0 && index < 4 ? `var(--p${index + 1})` : "var(--gray)";
}
