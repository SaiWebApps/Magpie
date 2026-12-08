import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  Button, Dialog, Heading, ListBox, ListBoxItem, Menu, MenuItem, MenuTrigger, Modal, ModalOverlay, Popover, Select,
  SelectValue, Separator, Switch, Tab, TabList, TabPanel, Tabs,
} from "react-aria-components";
import {
  api, ApiError, inTauri, openInBrowser, pickFolder, reveal, SERVER, ServerStarting, setStartAtLogin, SOMETHING_WRONG,
  startAtLogin, type Folder, type IBroadcastState, type RulePart, type Settings,
} from "./api";
import { ConnectSheet, useConnect } from "./Connect";
import { CHEVRONS, FOLDER, GEAR, NOTE } from "./icons";
import ibIcon from "./assets/ibroadcast.png";

type TabKey = "general" | "library" | "ibroadcast";
const TABS: { key: TabKey; label: string }[] = [
  { key: "general", label: "General" }, { key: "library", label: "Library" }, { key: "ibroadcast", label: "iBroadcast" },
];

const VIDEO_HEIGHTS: [number, string][] = [[0, "Best available"], [2160, "4K"], [1440, "1440p"], [1080, "1080p"], [720, "720p"]];

type DeleteChoice = "keep" | "trash" | "later" | "now";
const DELETE_CHOICES: [DeleteChoice, string][] = [
  ["keep", "Keep it on iBroadcast"], ["trash", "Move it to iBroadcast's trash"],
  ["later", "Delete it from iBroadcast after 30 days"], ["now", "Delete it from iBroadcast right away"],
];

const FIELD_LABELS = { title: "Title", artist: "Artist", album: "Album" } as const;
type RuleField = keyof typeof FIELD_LABELS;
type Sample = Record<RuleField, string>;

const PRESETS: RulePart[][] = [
  [{ field: "title" }],
  [{ field: "artist" }, { text: " - " }, { field: "title" }],
  [{ field: "title" }, { text: " - " }, { field: "artist" }],
  [{ field: "artist" }, { text: " - " }, { field: "album" }, { text: " - " }, { field: "title" }],
];
const FALLBACK_SAMPLE: Sample = { title: "One More Time", artist: "Daft Punk", album: "Discovery" };

const sameRule = (a: RulePart[], b: RulePart[]) => JSON.stringify(a) === JSON.stringify(b);

/** As the server names files: text between fields shows only between two
 * fields that have a value. */
function renderName(rule: RulePart[], sample: Sample): string {
  let out = "", pending = "";
  for (const part of rule) {
    if ("text" in part) { pending += part.text; continue; }
    const value = sample[part.field];
    if (!value) { pending = ""; continue; }
    if (out) out += pending;
    pending = "";
    out += value;
  }
  return `${out}.mp3`;
}

async function currentWindow() {
  const { getCurrentWindow } = await import("@tauri-apps/api/window");
  return getCurrentWindow();
}

/** Tells the library window to show what changed here. */
async function changed() {
  if (!inTauri) return;
  const { emit } = await import("@tauri-apps/api/event");
  await emit("settings-changed");
}

type Notice = { text: string; tone: "info" | "error" };

export default function SettingsWindow() {
  const start = (window as { __MAGPIE_SETTINGS_TAB__?: string }).__MAGPIE_SETTINGS_TAB__;
  const [tab, setTab] = useState<TabKey>(TABS.some((t) => t.key === start) ? start as TabKey : "general");
  const [settings, setSettings] = useState<Settings | null>(null);
  const [folders, setFolders] = useState<Folder[]>([]);
  const [ib, setIb] = useState<IBroadcastState | null>(null);
  const [login, setLogin] = useState<boolean | null>(null);
  const [sample, setSample] = useState<Sample>(FALLBACK_SAMPLE);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [starting, setStarting] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const shown = useRef(false);

  const fail = useCallback((e: unknown) => {
    if (e instanceof ServerStarting) { setStarting(true); return; }
    setNotice({ tone: "error", text: e instanceof ApiError ? e.message : SOMETHING_WRONG });
  }, []);

  const load = useCallback(async () => {
    try {
      const [s, f, i] = await Promise.all([api.settings(), api.folders(), api.ibroadcast()]);
      setSettings(s); setFolders(f.folders); setIb(i); setStarting(false);
    } catch (e) { fail(e); }
  }, [fail]);

  useEffect(() => {
    load();
    startAtLogin().then(setLogin).catch(() => setLogin(null));
    api.library().then((library) => {
      // The shortest song whose title, artist and album all differ makes the
      // clearest examples.
      const differ = (a: string, b: string) => a.toLowerCase() !== b.toLowerCase();
      const full = library.songs.filter((s) => s.kind === "audio" && s.title && s.artist && s.album
        && differ(s.title, s.artist) && differ(s.title, s.album) && differ(s.artist, s.album));
      const size = (s: { title: string; artist: string; album: string }) => s.title.length + s.artist.length + s.album.length;
      const song = full.reduce<(typeof full)[number] | undefined>((best, s) => (!best || size(s) < size(best) ? s : best), undefined);
      if (song) setSample({ title: song.title, artist: song.artist, album: song.album });
    }).catch(() => {});
  }, [load]);

  // Until the server answers, keep asking; afterwards, catch changes made
  // elsewhere (the library window, iBroadcast, a YouTube page).
  useEffect(() => {
    const timer = setInterval(load, starting || !settings ? 2000 : 5000);
    window.addEventListener("focus", load);
    return () => { clearInterval(timer); window.removeEventListener("focus", load); };
  }, [load, starting, settings]);

  useEffect(() => {
    if (!inTauri) return;
    let stop: (() => void) | undefined;
    import("@tauri-apps/api/event").then(({ listen }) => listen<string>("settings-tab", (e) => {
      if (TABS.some((t) => t.key === e.payload)) setTab(e.payload as TabKey);
    })).then((unlisten) => { stop = unlisten; });
    return () => stop?.();
  }, []);

  // Each tab opens the window to its height, keeping the width the person
  // chose; a window made shorter by hand scrolls. setSize can count the title
  // bar, so the content area is measured afterwards and the difference added.
  const loaded = !!settings;
  useLayoutEffect(() => {
    if (!inTauri || !root.current) return;
    const el = root.current;
    let cancelled = false;
    const fit = async () => {
      const { LogicalSize } = await import("@tauri-apps/api/dpi");
      const w = await currentWindow();
      const want = Math.min(Math.ceil(el.offsetHeight), 760);
      const width = window.innerWidth;
      await w.setSize(new LogicalSize(width, want));
      const got = (await w.innerSize()).height / (await w.scaleFactor());
      if (!cancelled && Math.abs(got - want) > 1) await w.setSize(new LogicalSize(width, want + (want - got)));
      if (!cancelled && !shown.current && (loaded || starting)) {
        shown.current = true;
        await w.show();
        await w.setFocus();
      }
    };
    fit();
    return () => { cancelled = true; };
  }, [tab, loaded, starting, ib?.account, folders.length]);

  useEffect(() => {
    const label = TABS.find((t) => t.key === tab)?.label ?? "Settings";
    if (inTauri) currentWindow().then((w) => w.setTitle(label));
    else document.title = label;
  }, [tab]);

  useEffect(() => {
    if (notice?.tone !== "info") return;
    const timer = setTimeout(() => setNotice((n) => (n === notice ? null : n)), 5000);
    return () => clearTimeout(timer);
  }, [notice]);

  const save = async (changes: Partial<Settings>) => {
    try { setSettings(await api.saveSettings(changes)); changed(); } catch (e) { fail(e); }
  };
  const folderCall = async (run: () => Promise<{ folders: Folder[] }>) => {
    try { setFolders((await run()).folders); changed(); } catch (e) { fail(e); }
  };

  const onConnected = useCallback(() => { setNotice({ tone: "info", text: "Connected to iBroadcast" }); load(); changed(); }, [load]);
  const { connect, open: connectOpen, setOpen: setConnectOpen } = useConnect(setIb, onConnected, fail);

  return (
    <div ref={root} className="settings-window">
      <Tabs selectedKey={tab} onSelectionChange={(key) => setTab(key as TabKey)}>
        <TabList aria-label="Settings" className="tab-bar">
          <Tab id="general" className="tab">{GEAR}<span>General</span></Tab>
          <Tab id="library" className="tab">{NOTE}<span>Library</span></Tab>
          <Tab id="ibroadcast" className="tab"><img className="fav" src={ibIcon} alt="" /><span>iBroadcast</span></Tab>
        </TabList>
        {!settings ? <div className="settings-loading"><span className="spin" aria-hidden /></div> : (
          <>
            <TabPanel id="general" className="tab-panel">
              <General settings={settings} login={login} onLogin={async (on) => {
                try { await setStartAtLogin(on); setLogin(on); } catch { setNotice({ tone: "error", text: "Magpie couldn't change that. Try again." }); }
              }} onRefresh={load} />
            </TabPanel>
            <TabPanel id="library" className="tab-panel">
              <LibraryTab settings={settings} folders={folders} sample={sample} save={save} folderCall={folderCall} />
            </TabPanel>
            <TabPanel id="ibroadcast" className="tab-panel">
              <IBroadcastTab settings={settings} ib={ib} save={save} onConnect={connect} onDisconnect={async () => {
                try { setIb(await api.disconnect()); changed(); setNotice({ tone: "info", text: "Disconnected from iBroadcast" }); } catch (e) { fail(e); }
              }} />
            </TabPanel>
          </>
        )}
      </Tabs>

      {notice && (
        <div className="toast glass" role="status">
          {notice.tone === "info" ? <span className="ok">✓</span> : <span className="ic crit">✕</span>}
          <span className="toast-text">{notice.text}</span>
          <Button className="x" aria-label="Dismiss" onPress={() => setNotice(null)}>✕</Button>
        </div>
      )}

      <ConnectSheet open={connectOpen} ib={ib} onOpenChange={setConnectOpen} onRetry={connect} />
    </div>
  );
}

// ---- layout ----

function Group({ title, children }: { title?: string; children: React.ReactNode }) {
  return (
    <section className="group">
      {title && <h3 className="group-title">{title}</h3>}
      <div className="group-box">{children}</div>
    </section>
  );
}

function Row({ label, children }: { label: React.ReactNode; children?: React.ReactNode }) {
  return <div className="row"><span className="row-name">{label}</span><div className="row-control">{children}</div></div>;
}

function SwitchRow({ label, on, disabled, onChange }: { label: string; on: boolean; disabled?: boolean; onChange: (on: boolean) => void }) {
  return (
    <Switch className="row switch-row" isSelected={on} isDisabled={disabled} onChange={onChange}>
      <span className="row-name">{label}</span><span className="track" />
    </Switch>
  );
}

function Choice<K extends string | number>({ label, value, options, onChange }: {
  label: string; value: K; options: [K, string][]; onChange: (value: K) => void;
}) {
  return (
    <Select aria-label={label} selectedKey={String(value)}
      onSelectionChange={(key) => {
        const picked = options.find(([k]) => String(k) === key);
        if (picked) onChange(picked[0]);
      }}>
      <Button className="btn popup"><SelectValue /><span className="chev" aria-hidden>{CHEVRONS}</span></Button>
      <Popover className="pop glass menu-pop" placement="bottom end" offset={4}>
        <ListBox className="suggest-list">
          {options.map(([k, text]) => <ListBoxItem key={String(k)} id={String(k)} textValue={text} className="mi">{text}</ListBoxItem>)}
        </ListBox>
      </Popover>
    </Select>
  );
}

// ---- General ----

function General({ settings, login, onLogin, onRefresh }: {
  settings: Settings; login: boolean | null; onLogin: (on: boolean) => void; onRefresh: () => void;
}) {
  const [setup, setSetup] = useState(false);
  return (
    <>
      <Group>
        <SwitchRow label="Open at Login" on={!!login} disabled={login === null} onChange={onLogin} />
        <Row label="Buttons on YouTube">
          {settings.stash_buttons ? <span className="muted">Installed</span>
            : <Button className="btn" onPress={() => setSetup(true)}>Set Up…</Button>}
        </Row>
      </Group>
      <SetUpSheet open={setup} installed={settings.stash_buttons} onClose={() => setSetup(false)} onCheck={onRefresh} />
    </>
  );
}

/** One step at a time. The last one waits until a YouTube page has talked to
 * Magpie, which is how Magpie knows the buttons are there. */
function SetUpSheet({ open, installed, onClose, onCheck }: {
  open: boolean; installed: boolean; onClose: () => void; onCheck: () => void;
}) {
  const [step, setStep] = useState(1);
  useEffect(() => { if (open) setStep(1); }, [open]);
  useEffect(() => {
    if (!open || step !== 3 || installed) return;
    const timer = setInterval(onCheck, 2000);
    return () => clearInterval(timer);
  }, [open, step, installed, onCheck]);

  const done = step === 3 && installed;
  return (
    <ModalOverlay isOpen={open} onOpenChange={(o) => !o && onClose()} isDismissable className="overlay">
      <Modal className="sheet setup-sheet">
        <Dialog className="sheet-dialog" aria-label="Set up the buttons on YouTube">
          {done ? (
            <>
              <Heading slot="title"><span className="ic good">✓</span> Magpie's buttons are on YouTube</Heading>
              <div className="sheet-buttons"><Button className="btn primary" autoFocus onPress={onClose}>Done</Button></div>
            </>
          ) : (
            <>
              <span className="step">Step {step} of 3</span>
              {step === 1 && <>
                <Heading slot="title">Get Tampermonkey for your browser</Heading>
                <Button className="btn" onPress={() => openInBrowser("https://www.tampermonkey.net/")}>Get Tampermonkey</Button>
              </>}
              {step === 2 && <>
                <Heading slot="title">Add Magpie's buttons to Tampermonkey</Heading>
                <Button className="btn" onPress={() => openInBrowser(`${SERVER}/magpie.user.js`)}>Add Buttons</Button>
              </>}
              {step === 3 && <>
                <Heading slot="title">Open any YouTube video</Heading>
                <p className="muted"><span className="spin" aria-hidden /> Waiting for YouTube…</p>
              </>}
              <div className="sheet-buttons">
                {step === 1 ? <Button className="btn" onPress={onClose}>Cancel</Button>
                  : <Button className="btn" onPress={() => setStep(step - 1)}>Back</Button>}
                {step < 3 ? <Button className="btn primary" onPress={() => setStep(step + 1)}>Continue</Button>
                  : <Button className="btn primary" onPress={() => openInBrowser("https://www.youtube.com/")}>Open YouTube</Button>}
              </div>
            </>
          )}
        </Dialog>
      </Modal>
    </ModalOverlay>
  );
}

// ---- Library ----

function LibraryTab({ settings, folders, sample, save, folderCall }: {
  settings: Settings; folders: Folder[]; sample: Sample;
  save: (changes: Partial<Settings>) => void;
  folderCall: (run: () => Promise<{ folders: Folder[] }>) => void;
}) {
  const [picked, setPicked] = useState<string | null>(null);
  const songs = folders.find((f) => f.audio_default);
  const videos = folders.find((f) => f.video_default);
  const others = folders.filter((f) => !f.audio_default && !f.video_default);
  const selected = others.find((f) => f.path === picked);

  const choose = async (kind: "audio" | "video") => {
    const path = await pickFolder(kind === "audio" ? "Save songs to" : "Save videos to");
    if (path) folderCall(async () => { await api.addFolder(path); return api.setDefault(kind, path); });
  };
  const locate = async (folder: Folder) => {
    const path = await pickFolder(`Where is “${folder.name}” now?`);
    if (!path) return;
    folderCall(async () => {
      await api.addFolder(path);
      if (folder.audio_default) await api.setDefault("audio", path);
      if (folder.video_default) await api.setDefault("video", path);
      return api.removeFolder(folder.path);
    });
  };
  const add = async () => {
    const path = await pickFolder("Include songs from");
    if (path) folderCall(() => api.addFolder(path));
  };
  const remove = () => {
    if (!selected) return;
    setPicked(null);
    folderCall(() => api.removeFolder(selected.path));
  };

  return (
    <>
      <Group title="Songs">
        <Row label="Save to"><FolderPicker folder={songs} onChoose={() => choose("audio")} onLocate={locate} /></Row>
        <SwitchRow label="Put each album in its own folder" on={settings.album_folders} onChange={(on) => save({ album_folders: on })} />
        <Row label="File names"><NamePicker rule={settings.name_rule} sample={sample} onChange={(name_rule) => save({ name_rule })} /></Row>
      </Group>
      <Group title="Videos">
        <Row label="Save to"><FolderPicker folder={videos} onChoose={() => choose("video")} onLocate={locate} /></Row>
        <Row label="Quality">
          <Choice label="Quality" value={settings.video_max_height} options={VIDEO_HEIGHTS}
            onChange={(video_max_height) => save({ video_max_height })} />
        </Row>
      </Group>
      <Group title="Also include songs from">
        {others.length ? (
          <ListBox aria-label="Also include songs from" className="folder-list" selectionMode="single"
            selectedKeys={picked ? [picked] : []}
            onSelectionChange={(keys) => { const [key] = [...(keys as Set<React.Key>)]; setPicked(key == null ? null : String(key)); }}>
            {others.map((f) => (
              <ListBoxItem key={f.path} id={f.path} textValue={f.name} className="folder-item">
                {f.exists ? <span className="folder-ic">{FOLDER}</span> : <span className="ic warn">!</span>}
                <span className={`grow${f.exists ? "" : " dim-text"}`} title={f.display}>{f.name}</span>
                {!f.exists && <Button className="btn small" onPress={() => locate(f)}>Locate…</Button>}
              </ListBoxItem>
            ))}
          </ListBox>
        ) : <div className="row"><span className="row-name dim-text">None</span></div>}
        <div className="list-bar">
          <Button className="list-btn" aria-label="Add a folder" onPress={add}>+</Button>
          <Button className="list-btn" aria-label="Remove the selected folder" isDisabled={!selected} onPress={remove}>−</Button>
        </div>
      </Group>
    </>
  );
}

function FolderPicker({ folder, onChoose, onLocate }: { folder?: Folder; onChoose: () => void; onLocate: (f: Folder) => void }) {
  const act = (key: React.Key) => {
    if (key === "finder" && folder) reveal(folder.path);
    else if (key === "locate" && folder) onLocate(folder);
    else if (key === "choose") onChoose();
  };
  return (
    <MenuTrigger>
      <Button className="btn popup" aria-label={folder ? folder.name : "Choose a folder"}>
        {folder && !folder.exists ? <span className="ic warn">!</span> : <span className="folder-ic">{FOLDER}</span>}
        <span title={folder?.display}>{folder ? folder.name : "Choose…"}</span>
        <span className="chev" aria-hidden>{CHEVRONS}</span>
      </Button>
      <Popover className="pop glass menu-pop" placement="bottom end" offset={4}>
        <Menu className="where-menu" aria-label="Folder" onAction={act}>
          {folder && (
            <MenuItem id="current" className="mi" isDisabled>
              <span className="ck">✓</span><span className="grow">{folder.name}</span>
            </MenuItem>
          )}
          {folder && <Separator className="menu-sep" />}
          {folder?.exists && <MenuItem id="finder" className="mi">Show in Finder</MenuItem>}
          {folder && !folder.exists && <MenuItem id="locate" className="mi">Locate…</MenuItem>}
          <MenuItem id="choose" className="mi">Choose Another Folder…</MenuItem>
        </Menu>
      </Popover>
    </MenuTrigger>
  );
}

function NamePicker({ rule, sample, onChange }: { rule: RulePart[]; sample: Sample; onChange: (rule: RulePart[]) => void }) {
  const [custom, setCustom] = useState(false);
  const preset = PRESETS.findIndex((p) => sameRule(p, rule));
  const act = (key: React.Key) => {
    if (key === "custom") setCustom(true);
    else if (typeof key === "string" && key.startsWith("p")) onChange(PRESETS[Number(key.slice(1))]);
  };
  return (
    <>
      <MenuTrigger>
        <Button className="btn popup"><span>{renderName(rule, sample)}</span><span className="chev" aria-hidden>{CHEVRONS}</span></Button>
        <Popover className="pop glass menu-pop" placement="bottom end" offset={4}>
          <Menu className="where-menu" aria-label="File names" onAction={act}>
            {preset < 0 && (
              <MenuItem id="mine" className="mi" isDisabled>
                <span className="ck">✓</span><span className="grow">{renderName(rule, sample)}</span>
              </MenuItem>
            )}
            {PRESETS.map((p, i) => (
              <MenuItem key={i} id={`p${i}`} textValue={renderName(p, sample)} className="mi">
                <span className="ck">{i === preset ? "✓" : ""}</span><span className="grow">{renderName(p, sample)}</span>
              </MenuItem>
            ))}
            <Separator className="menu-sep" />
            <MenuItem id="custom" className="mi"><span className="ck" /><span className="grow">Custom…</span></MenuItem>
          </Menu>
        </Popover>
      </MenuTrigger>
      <ModalOverlay isOpen={custom} onOpenChange={setCustom} isDismissable className="overlay">
        <Modal className="sheet">
          <Dialog className="sheet-dialog" aria-label="File names">
            {({ close }) => (
              <>
                <Heading slot="title">{renderName(rule, sample)}</Heading>
                <RuleEditor rule={rule} onChange={onChange} />
                <div className="sheet-buttons"><Button className="btn primary" onPress={close}>Done</Button></div>
              </>
            )}
          </Dialog>
        </Modal>
      </ModalOverlay>
    </>
  );
}

/** Fields and the text between them. The last field can't be removed. */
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
          {!("field" in part && fields === 1) && (
            <Button className="chip-x" aria-label="Remove" onPress={() => onChange(without(i))}>✕</Button>
          )}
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

// ---- iBroadcast ----

function IBroadcastTab({ settings, ib, save, onConnect, onDisconnect }: {
  settings: Settings; ib: IBroadcastState | null; save: (changes: Partial<Settings>) => void;
  onConnect: () => void; onDisconnect: () => void;
}) {
  const [asking, setAsking] = useState(false);
  const account = ib?.account ?? "not_connected";
  if (account === "not_connected") {
    return (
      <Group>
        <Row label="iBroadcast"><Button className="btn primary" onPress={onConnect}>Connect…</Button></Row>
      </Group>
    );
  }
  const deleting: DeleteChoice = settings.ibroadcast_delete ? settings.ibroadcast_delete_when : "keep";
  return (
    <>
      <Group>
        <Row label={account === "connected" ? "Connected" : "Magpie can't see your iBroadcast library"}>
          {account === "needs_permission" && <Button className="btn primary" onPress={onConnect}>Allow Access…</Button>}
          <Button className="btn" onPress={() => setAsking(true)}>Disconnect…</Button>
        </Row>
      </Group>
      <Group>
        <SwitchRow label="Upload new songs" on={settings.ibroadcast_upload} onChange={(on) => save({ ibroadcast_upload: on })} />
        <Row label="When you delete a song">
          <Choice label="When you delete a song" value={deleting} options={DELETE_CHOICES}
            onChange={(choice) => save(choice === "keep" ? { ibroadcast_delete: false }
              : { ibroadcast_delete: true, ibroadcast_delete_when: choice })} />
        </Row>
        {(deleting === "now" || deleting === "later") && (
          <div className="row"><span className="row-name muted">
            iBroadcast can only delete a song by emptying its whole trash, so everything else in your iBroadcast trash is deleted too.
          </span></div>
        )}
      </Group>
      <ModalOverlay isOpen={asking} onOpenChange={setAsking} isDismissable className="overlay">
        <Modal className="sheet alert">
          <Dialog role="alertdialog" className="sheet-dialog">
            {({ close }) => (
              <>
                <Heading slot="title">Disconnect from iBroadcast?</Heading>
                <div className="sheet-buttons">
                  <Button className="btn" autoFocus onPress={close}>Cancel</Button>
                  <Button className="btn danger" onPress={() => { close(); onDisconnect(); }}>Disconnect</Button>
                </div>
              </>
            )}
          </Dialog>
        </Modal>
      </ModalOverlay>
    </>
  );
}

/** Folders take categorical slots 1–4 in their list order, never cycled
 * (past the fourth a folder is gray). */
export function placeColor(index: number): string {
  return index >= 0 && index < 4 ? `var(--p${index + 1})` : "var(--gray)";
}
