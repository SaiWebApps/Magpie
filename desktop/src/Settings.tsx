import { useEffect, useRef, useState } from "react";
import {
  Button, Dialog, Heading, ListBox, ListBoxItem, Menu, MenuItem, MenuTrigger, Modal, ModalOverlay, Popover, Select,
  SelectValue, Separator, Switch,
} from "react-aria-components";
import {
  api, openInBrowser, pickFolder, reveal, SERVER, setStartAtLogin, startAtLogin,
  type Account, type Folder, type IBroadcastState, type RulePart, type Settings,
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
  onFail: (e: unknown) => void;
  onNotice: (text: string) => void;
};

const VIDEO_HEIGHTS: [number, string][] = [[0, "Best"], [2160, "2160p"], [1440, "1440p"], [1080, "1080p"], [720, "720p"]];
const FIELD_LABELS = { title: "Title", artist: "Artist", album: "Album" } as const;
type RuleField = keyof typeof FIELD_LABELS;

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

function SettingsBody({ section, onClose, account, folders, onFolders, onConnect, onDisconnected, onFail, onNotice }: Props) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [login, setLogin] = useState<boolean | null>(null);
  const youtube = useRef<HTMLElement>(null);

  useEffect(() => {
    api.settings().then(setSettings).catch(onFail);
    startAtLogin().then(setLogin).catch(() => setLogin(null));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (settings && section === "youtube") youtube.current?.scrollIntoView({ block: "start" });
  }, [settings, section]);

  const save = async (changes: Partial<Settings>) => {
    try { setSettings(await api.saveSettings(changes)); } catch (e) { onFail(e); }
  };

  const folderCall = async (run: () => Promise<{ folders: Folder[] }>) => {
    try { onFolders((await run()).folders); } catch (e) { onFail(e); }
  };
  const change = async (kind: "audio" | "video") => {
    const path = await pickFolder(kind === "audio" ? "Save songs to" : "Save videos to");
    if (!path) return;
    folderCall(async () => { await api.addFolder(path); return api.setDefault(kind, path); });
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

  const place = (f: Folder) => (
    <>
      <span className="dot" style={{ background: placeColor(folders.indexOf(f)) }} />
      <span className="folder-path">{f.path}</span>
      {!f.exists && <span className="crit-text">Not found</span>}
      {f.exists
        ? <Button className="link" onPress={() => reveal(f.path)}>Show</Button>
        : <Button className="link" onPress={() => locate(f)}>Locate…</Button>}
    </>
  );
  const songs = folders.find((f) => f.audio_default);
  const videos = folders.find((f) => f.video_default);
  const others = folders.filter((f) => !f.audio_default && !f.video_default);

  return (
    <>
      <div className="sheet-head">
        <Heading slot="title">Settings</Heading>
        <Button className="btn" onPress={onClose}>Done</Button>
      </div>
      {!settings ? <div className="empty"><span className="spin" aria-hidden /></div> : (
        <div className="settings">
          <section>
            <h3>Saving</h3>
            {([["audio", "Songs", songs], ["video", "Videos", videos]] as const).map(([kind, label, f]) => (
              <div key={kind} className={`folder-row${f && !f.exists ? " gone" : ""}`}>
                <span className="row-label">{label}</span>
                {f && place(f)}
                <Button className="btn" onPress={() => change(kind)}>Change…</Button>
              </div>
            ))}
            <Switch className="switch" isSelected={settings.album_folders} onChange={(on) => save({ album_folders: on })}>
              <span className="track" />A folder for each Album
            </Switch>
            <div className="line">
              <span className="row-label wide">Largest video size</span>
              <Select aria-label="Largest video size" selectedKey={String(settings.video_max_height)}
                onSelectionChange={(key) => key != null && save({ video_max_height: Number(key) })}>
                <Button className="btn"><SelectValue /><span className="chev" aria-hidden>⌄</span></Button>
                <Popover className="pop glass menu-pop" placement="bottom start" offset={4}>
                  <ListBox className="suggest-list">
                    {VIDEO_HEIGHTS.map(([height, label]) => (
                      <ListBoxItem key={height} id={String(height)} textValue={label} className="mi">{label}</ListBoxItem>
                    ))}
                  </ListBox>
                </Popover>
              </Select>
            </div>
          </section>

          <section>
            <h3>Naming</h3>
            <div className="line">
              <span className="row-label wide">File name</span>
              <RuleEditor rule={settings.name_rule} onChange={(name_rule) => save({ name_rule })} />
            </div>
          </section>

          <section>
            <h3>Library</h3>
            <div className="line">
              <h4>Other folders</h4>
              <span className="grow" />
              <Button className="btn" onPress={addFolder}>Add Folder…</Button>
            </div>
            <div className="folders">
              {others.map((f) => (
                <div key={f.path} className={`folder-row${f.exists ? "" : " gone"}`}>
                  {place(f)}
                  <Button className="link" onPress={() => folderCall(() => api.removeFolder(f.path))}>Remove</Button>
                </div>
              ))}
            </div>
          </section>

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
              <span className="track" />Back up songs automatically
            </Switch>
            <Switch className="switch" isSelected={settings.ibroadcast_delete} onChange={(on) => save({ ibroadcast_delete: on })}>
              <span className="track" />Delete from iBroadcast too
            </Switch>
          </section>

          <section ref={youtube}>
            <h3>Magpie</h3>
            {login !== null && (
              <Switch className="switch" isSelected={login} onChange={async (on) => { await setStartAtLogin(on); setLogin(on); }}>
                <span className="track" />Open at login
              </Switch>
            )}
            <div className="line">
              <span>Stash buttons on YouTube</span>
              <span className="grow" />
              {settings.stash_buttons ? <span className="on-text"><span className="ic good">✓</span>On</span> : <>
                <Button className="btn" onPress={() => openInBrowser("https://www.tampermonkey.net/")}>Get Tampermonkey</Button>
                <Button className="btn primary" onPress={() => openInBrowser(`${SERVER}/magpie.user.js`)}>Add Stash Buttons</Button>
              </>}
            </div>
          </section>
        </div>
      )}
    </>
  );
}

/** The name rule, as in the Stash form: fields and the text between them.
 * The last field can't be removed. */
function RuleEditor({ rule, onChange }: { rule: RulePart[]; onChange: (rule: RulePart[]) => void }) {
  const [fresh, setFresh] = useState<number | null>(null);
  const fields = rule.filter((part) => "field" in part).length;
  const without = (i: number) => rule.filter((_, j) => j !== i);
  const add = (key: React.Key) => {
    if (key === "text") {
      setFresh(rule.length);
      onChange([...rule, { text: " - " }]);
    } else {
      onChange([...rule, { field: key as RuleField }]);
    }
  };
  return (
    <div className="chips">
      {rule.map((part, i) => (
        <span key={i} className="chip">
          {"field" in part ? <span>{FIELD_LABELS[part.field]}</span> : (
            <TextPart value={part.text} focus={fresh === i}
              onCommit={(text) => { setFresh(null); onChange(text ? rule.map((p, j) => (j === i ? { text } : p)) : without(i)); }} />
          )}
          <Button className="chip-x" aria-label="Remove" isDisabled={"field" in part && fields === 1}
            onPress={() => onChange(without(i))}>✕</Button>
        </span>
      ))}
      <MenuTrigger>
        <Button className="chip-add" aria-label="Add">＋</Button>
        <Popover className="pop glass menu-pop" placement="bottom start" offset={4}>
          <Menu className="where-menu" aria-label="Add" onAction={add}>
            {(Object.keys(FIELD_LABELS) as RuleField[]).map((field) => (
              <MenuItem key={field} id={field} className="mi">{FIELD_LABELS[field]}</MenuItem>
            ))}
            <Separator className="menu-sep" />
            <MenuItem id="text" className="mi">Text</MenuItem>
          </Menu>
        </Popover>
      </MenuTrigger>
    </div>
  );
}

function TextPart({ value, focus, onCommit }: { value: string; focus: boolean; onCommit: (text: string) => void }) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  return (
    <input aria-label="Text" value={text} spellCheck={false} autoFocus={focus}
      onFocus={(e) => { if (focus) e.currentTarget.select(); }}
      onChange={(e) => setText(e.currentTarget.value)}
      onBlur={() => { if (text !== value || !text) onCommit(text); }}
      onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); e.currentTarget.blur(); } }} />
  );
}

/** Folders take categorical slots 1–4 in their list order, never cycled
 * (past the fourth a folder is gray). */
export function placeColor(index: number): string {
  return index >= 0 && index < 4 ? `var(--p${index + 1})` : "var(--gray)";
}
