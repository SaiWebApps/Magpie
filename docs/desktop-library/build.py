#!/usr/bin/env python3
"""Build docs/desktop-library/index.html, the plan for the Magpie library app.

Edit the content here and re-run; never edit index.html by hand."""

from pathlib import Path

GH = "https://github.com/SaiWebApps/Magpie/blob/main/"
SK = "file:///Applications/Magpie/.claude/skills/"
TC = "https://github.com/cyberdeliaAI/tagcast/blob/main/src/tagcast/"
HIG = "https://developer.apple.com/design/human-interface-guidelines/"


def a(href, text):
    return f'<a href="{href}">{text}</a>'


def code(*links):
    return '<p class="code"><span>Code:</span> ' + " · ".join(links) + "</p>"


def test(text):
    return f'<p class="test"><span>Test:</span> {text}</p>'


def fig(n, body, caption, wide=False):
    cls = ' class="wide"' if wide else ""
    return (f'<figure id="fig{n}"{cls}>{body}<figcaption><b>Figure {n}.</b> {caption}</figcaption></figure>')


CSS = r"""
:root{color-scheme:light dark;
 --page:#f9f9f7;--surface:#fcfcfb;--ink:#0b0b0b;--ink2:#52514e;--muted:#898781;--line:#e1e0d9;
 --accent:#2a78d6;--good:#0ca30c;--goodtext:#006300;--warn:#fab219;--crit:#d03b3b;
 --win:#ffffff;--side:rgba(236,236,233,.82);--sel:#2a78d6;--selink:#fff;--row:#f4f4f1;--chrome:#ececea;--field:#fff}
@media (prefers-color-scheme:dark){:root{
 --page:#0d0d0d;--surface:#1a1a19;--ink:#f0efec;--ink2:#c3c2b7;--muted:#898781;--line:#2c2c2a;
 --accent:#3987e5;--goodtext:#0ca30c;--win:#1e1e1d;--side:rgba(42,42,40,.85);--sel:#3987e5;--row:#232322;
 --chrome:#2a2a28;--field:#151514}}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);font:16px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:780px;margin:0 auto;padding:56px 24px 96px}
h1{font-size:30px;line-height:1.25;margin:0 0 36px;letter-spacing:-.01em}
h2{font-size:21px;line-height:1.35;margin:52px 0 12px;letter-spacing:-.005em}
h3{font-size:16px;margin:26px 0 6px}
p,li{color:var(--ink)}
ul,ol{padding-left:22px}
li{margin:4px 0}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
code{font:13.5px ui-monospace,SFMono-Regular,Menlo,monospace;background:var(--row);padding:1px 5px;border-radius:5px}
.code,.test{font-size:14.5px;color:var(--ink2);margin:8px 0}
.code span,.test span{font-weight:600;color:var(--ink)}
figure{margin:26px 0 30px}
figure.wide{width:min(980px,calc(100vw - 48px));position:relative;left:50%;transform:translateX(-50%)}
figure.wide figcaption{max-width:732px;margin-left:auto;margin-right:auto}
figcaption{font-size:14px;color:var(--ink2);margin-top:10px}
/* ---- mockups ---- */
.win{background:var(--win);border:1px solid rgba(127,127,127,.28);border-radius:12px;overflow:hidden;
 box-shadow:0 18px 40px rgba(0,0,0,.14),0 2px 6px rgba(0,0,0,.08);font:13px/1.4 system-ui,-apple-system,sans-serif;color:var(--ink)}
.tbar{height:44px;display:flex;align-items:center;gap:10px;padding:0 12px;background:var(--chrome);border-bottom:1px solid var(--line)}
.dots{display:flex;gap:7px;width:62px}.dots i{width:12px;height:12px;border-radius:50%;display:block}
.dots i:nth-child(1){background:#ff5f57}.dots i:nth-child(2){background:#febc2e}.dots i:nth-child(3){background:#28c840}
.ttl{font-weight:600}
.search{margin-left:auto;width:190px;height:26px;border-radius:7px;background:var(--field);border:1px solid var(--line);
 color:var(--muted);display:flex;align-items:center;padding:0 9px;font-size:12.5px}
.tbtn{width:28px;height:26px;border-radius:7px;display:flex;align-items:center;justify-content:center;color:var(--ink2)}
.body{display:flex;min-height:250px}
.side{width:178px;flex:none;background:var(--side);border-right:1px solid var(--line);padding:10px 8px;backdrop-filter:blur(20px)}
.sh{font-size:11px;font-weight:600;color:var(--muted);margin:10px 8px 3px}
.si{display:flex;align-items:center;gap:7px;padding:4px 8px;border-radius:6px;color:var(--ink)}
.si .n{margin-left:auto;color:var(--muted);font-variant-numeric:tabular-nums}
.si.on{background:var(--sel);color:var(--selink)}.si.on .n{color:rgba(255,255,255,.8)}
.si.add{color:var(--muted)}
.ic{width:16px;text-align:center;flex:none;color:var(--accent)}.si.on .ic{color:#fff}
.badge{margin-left:auto;background:var(--warn);color:#0b0b0b;border-radius:9px;padding:0 6px;font-size:11px;font-weight:600}
.content{flex:1;min-width:0;display:flex;flex-direction:column;overflow:hidden}
table.t{width:100%;border-collapse:collapse;font-size:12.5px}
.t th{font-weight:600;color:var(--ink2);text-align:left;padding:6px 10px;border-bottom:1px solid var(--line);white-space:nowrap}
.t th.sorted::after{content:" ▴";color:var(--muted)}
.t td{padding:5px 10px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:210px}
.t tr:nth-child(even) td{background:var(--row)}
.t tr.on td{background:var(--sel);color:var(--selink)}
.t tr.on .st{color:var(--selink)}.t tr.on .st i{color:var(--selink)}
.st{display:inline-flex;align-items:center;gap:5px;color:var(--ink2)}
.st i{font-style:normal;font-weight:700;width:14px;text-align:center}
.st.good i{color:var(--good)}.st.warn i{color:#b07800}.st.crit i{color:var(--crit)}
@media (prefers-color-scheme:dark){.st.warn i{color:var(--warn)}}
.spin{width:11px;height:11px;border-radius:50%;border:2px solid var(--line);border-top-color:var(--muted);display:inline-block}
.insp{width:210px;flex:none;border-left:1px solid var(--line);padding:14px;font-size:12.5px}
.insp h4{margin:0 0 2px;font-size:14px}
.insp .sub{color:var(--muted);margin-bottom:12px}
.kv{display:grid;grid-template-columns:62px 1fr;gap:4px 8px;margin-bottom:12px}
.kv dt{color:var(--muted)}.kv dd{margin:0;overflow:hidden;text-overflow:ellipsis}
.note{background:var(--row);border-radius:8px;padding:8px 9px;margin-bottom:12px;color:var(--ink2)}
.btn{display:inline-block;padding:4px 11px;border-radius:6px;background:var(--field);border:1px solid var(--line);
 color:var(--ink);font-size:12.5px;margin:0 4px 6px 0;white-space:nowrap}
.btn.pri{background:var(--accent);border-color:var(--accent);color:#fff}
.edit{display:inline-block;background:var(--field);color:var(--ink);border:2px solid var(--accent);border-radius:4px;padding:0 4px;min-width:170px}
.hint{display:block;color:var(--muted);font-size:11.5px;margin-top:3px;white-space:normal}
.ctx{position:absolute;background:var(--win);border:1px solid rgba(127,127,127,.3);border-radius:8px;padding:4px;
 box-shadow:0 10px 28px rgba(0,0,0,.2);min-width:196px;font-size:13px}
.ctx div{padding:4px 10px;border-radius:5px}.ctx div.hl{background:var(--sel);color:#fff}
.ctx hr{border:0;border-top:1px solid var(--line);margin:4px 6px}
.ctx .k{float:right;color:var(--muted)}.ctx div.hl .k{color:rgba(255,255,255,.8)}
.ctx .dim{color:var(--muted)}
.stage{position:relative}
/* YouTube popover */
.yt{background:#0f0f0f;border-radius:12px;padding:22px;display:flex;gap:20px;align-items:flex-start;font:14px/1.4 Roboto,Arial,sans-serif;color:#fff}
.ytbtn{display:inline-flex;align-items:center;height:36px;border-radius:18px;background:rgba(255,255,255,.1);overflow:hidden}
.ytbtn b{font-weight:500;padding:0 12px 0 16px}.ytbtn em{border-left:1px solid rgba(255,255,255,.2);padding:0 10px;font-style:normal}
.pop{background:#282828;border:1px solid rgba(255,255,255,.15);border-radius:8px;padding:4px 0;min-width:200px;box-shadow:0 4px 16px rgba(0,0,0,.4)}
.pop div{padding:8px 16px;color:rgba(255,255,255,.85)}.pop .cur{color:#3ea6ff}
.pop .lbl{font-size:12px;color:rgba(255,255,255,.5);padding:8px 16px 2px}
.pop hr{border:0;border-top:1px solid rgba(255,255,255,.12);margin:4px 0}
/* alert */
.alert{width:290px;margin:0 auto;background:var(--win);border-radius:14px;border:1px solid rgba(127,127,127,.3);
 box-shadow:0 20px 50px rgba(0,0,0,.25);padding:20px 18px 16px;text-align:center;font:13px/1.45 system-ui,-apple-system,sans-serif}
.appicon{width:52px;height:52px;border-radius:12px;margin:0 auto 10px;background:linear-gradient(145deg,#2a78d6,#6250d6);
 display:flex;align-items:center;justify-content:center;color:#fff;font-size:26px}
.alert b{display:block;font-size:13.5px;margin-bottom:6px}
.alert p{margin:0 0 14px;color:var(--ink2);font-size:12px}
.alert .row{display:flex;gap:8px}.alert .row span{flex:1;padding:5px 0;border-radius:6px;background:var(--row);border:1px solid var(--line)}
.alert .row .pri{background:var(--accent);color:#fff;border-color:var(--accent)}
.backdrop{background:repeating-linear-gradient(135deg,var(--row) 0 10px,var(--surface) 10px 20px);border-radius:12px;padding:34px 0}
/* sync */
.tiles{display:flex;gap:10px;padding:14px 14px 4px}
.tile{flex:1;border:1px solid var(--line);border-radius:10px;padding:10px 12px;background:var(--surface)}
.tile .v{font-size:24px;font-weight:600;line-height:1.1}.tile .l{color:var(--ink2);font-size:12px;display:flex;gap:5px;align-items:center}
.grp{padding:10px 14px 4px}.grp h5{margin:0 0 6px;font-size:13px;display:flex;align-items:center;gap:8px}
.grp h5 .btn{margin:0 0 0 auto}
.diff{display:grid;grid-template-columns:1.3fr 1fr 1fr;gap:0;font-size:12.5px;border:1px solid var(--line);border-radius:8px;overflow:hidden}
.diff div{padding:5px 9px;border-top:1px solid var(--line);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.diff .h{border-top:0;color:var(--muted);font-weight:600;background:var(--row)}
.old{color:var(--muted);text-decoration:line-through}
/* settings + menu */
.pair{display:flex;gap:22px;align-items:flex-start;flex-wrap:wrap}
.mbar{background:var(--chrome);border-radius:8px 8px 0 0;height:24px;display:flex;justify-content:flex-end;align-items:center;padding:0 12px;gap:14px;color:var(--ink2);font-size:12px;width:260px}
.mbar .me{background:var(--sel);color:#fff;border-radius:4px;padding:0 6px}
.set{width:400px}
.tabs{display:flex;justify-content:center;gap:18px;padding:8px 0 6px;background:var(--chrome);border-bottom:1px solid var(--line);font-size:11.5px;color:var(--ink2)}
.tabs span{display:flex;flex-direction:column;align-items:center;padding:3px 8px;border-radius:6px}.tabs .on{background:var(--row);color:var(--accent)}
.form{display:grid;grid-template-columns:130px 1fr;gap:12px 10px;padding:18px 22px;font-size:13px;align-items:center}
.form .r{text-align:right;color:var(--ink2)}
.sel{display:inline-flex;align-items:center;justify-content:space-between;min-width:150px;padding:3px 8px;border-radius:6px;border:1px solid var(--line);background:var(--field)}
.form .help{grid-column:2;color:var(--muted);font-size:11.5px;margin-top:-6px}
"""

DOTS = '<div class="dots"><i></i><i></i><i></i></div>'

SIDEBAR = """
<aside class="side">
 <div class="sh">Library</div>
 <div class="si{all}"><span class="ic">♫</span>All Music<span class="n">524</span></div>
 <div class="sh">Folders</div>
 <div class="si{music}"><span class="ic">★</span>Music<span class="n">524</span></div>
 <div class="si"><span class="ic">▶</span>Movies<span class="n">0</span></div>
 <div class="si add"><span class="ic">+</span>Add Folder…</div>
 <div class="sh">iBroadcast</div>
 <div class="si"><span class="ic">⟳</span>Sync<span class="badge">4</span></div>
</aside>"""


def sidebar(selected):
    return SIDEBAR.format(all=" on" if selected == "all" else "", music=" on" if selected == "music" else "")


GOOD = '<span class="st good"><i>✓</i>In iBroadcast</span>'
WARN = '<span class="st warn"><i>!</i>Review</span>'
BUSY = '<span class="st"><span class="spin"></span>Sending…</span>'

FIG_FOLDERS = fig(1, f"""
<div class="win stage" style="max-width:520px">
 <div class="tbar">{DOTS}<span class="ttl">Music</span></div>
 <div class="body" style="min-height:220px">{sidebar('music')}
  <div class="content" style="padding:14px;color:var(--muted)">524 songs</div>
 </div>
 <div class="ctx" style="left:150px;top:150px">
  <div class="dim">✓ Audio downloads go here</div>
  <div class="hl">Use for Video Downloads</div>
  <hr><div>Show in Finder</div><hr><div>Remove from List…</div>
 </div>
</div>""", "The sidebar lists every library folder. A star marks the audio default, and a play symbol marks the video default. Right-clicking a folder sets either default.")

FIG_POPOVER = fig(2, """
<div class="yt">
 <div class="ytbtn"><b>⤓ Stash</b><em>▾</em></div>
 <div class="pop">
  <div class="cur">Audio (MP3)</div><div>Video (MP4)</div>
  <hr><div class="lbl">Save to</div>
  <div class="cur">Music — default</div><div>Movies</div>
 </div>
</div>""", "The Stash menu lists the library folders under the format choice. The blue entries are the format and folder the next stash uses.")

FIG_RENAME = fig(3, f"""
<div class="win">
 <div class="tbar">{DOTS}<span class="ttl">Music</span><span class="search">⌕ Search</span></div>
 <table class="t">
  <tr><th class="sorted">Name</th><th>Album</th><th>iBroadcast</th></tr>
  <tr><td>Dune_WormRide</td><td>Dune</td><td>{GOOD}</td></tr>
  <tr><td><span class="edit">Hearts2Hearts_Rude</span><span class="hint">Album Hearts2Hearts · Title Hearts2Hearts_Rude</span></td><td>Heart2Hearts</td><td>{GOOD}</td></tr>
  <tr><td>Equalizer_DestroyingTheEvidence</td><td>Equalizer</td><td>{BUSY}</td></tr>
  <tr><td>Marvel_ByeByeBye</td><td>Marvel</td><td>{GOOD}</td></tr>
 </table>
</div>""", "Return opens the name for editing. The line under the field shows the album and title the new name produces. While a change is sent to iBroadcast, the song shows a spinner until a library download confirms it.")

FIG_DELETE = fig(4, """
<div class="backdrop"><div class="alert">
 <div class="appicon">♫</div>
 <b>Delete “AC3_Farewell”?</b>
 <p>The file moves to the Trash. iBroadcast permanently deletes its copy and its plays.</p>
 <div class="row"><span>Cancel</span><span class="pri">Delete</span></div>
</div></div>""", "The delete alert for one song. With several songs selected, the title gives the number of songs instead of the name.")

FIG_SYNC = fig(5, f"""
<div class="win">
 <div class="tbar">{DOTS}<span class="ttl">Sync</span><span class="search" style="width:auto;margin-left:auto;color:var(--ink2)">Checked 2 minutes ago</span></div>
 <div class="body">{sidebar('none')}
 <div class="content">
  <div class="tiles">
   <div class="tile"><div class="v">520</div><div class="l"><span class="st good"><i>✓</i></span>Matching</div></div>
   <div class="tile"><div class="v">4</div><div class="l"><span class="st warn"><i>!</i></span>To review</div></div>
   <div class="tile"><div class="v">46</div><div class="l">Track numbers only, hidden</div></div>
  </div>
  <div class="grp"><h5>Renamed in iBroadcast · 3 <span class="btn pri">Use iBroadcast Names</span></h5>
   <div class="diff">
    <div class="h">Song</div><div class="h">This Mac</div><div class="h">iBroadcast</div>
    <div>Equalizer_DestroyingTheEvidence</div><div class="old">Equalizer2</div><div>Equalizer</div>
    <div>Hearts2Hearts_Rude</div><div class="old">Heart2Hearts</div><div>Hearts2Hearts</div>
    <div>Marvel_ByeByeBye</div><div class="old">no album</div><div>Marvel</div>
   </div></div>
  <div class="grp" style="padding-bottom:14px"><h5>Changed on this Mac · 1 <span class="btn">Send to iBroadcast</span></h5>
   <div class="diff">
    <div class="h">Song</div><div class="h">This Mac</div><div class="h">iBroadcast</div>
    <div>AC4_Chase</div><div>AC</div><div class="old">AC4</div>
   </div></div>
 </div></div>
</div>""", "The Sync view counts matching songs and lists each difference with the action that resolves it. Old values are struck through.", wide=True)

FIG_WINDOW = fig(6, f"""
<div class="win">
 <div class="tbar">{DOTS}<span class="ttl">All Music</span><span class="search">⌕ Search 524 songs</span><span class="tbtn">ⓘ</span></div>
 <div class="body">{sidebar('all')}
  <div class="content">
   <table class="t">
    <tr><th class="sorted">Name</th><th>Album</th><th>Folder</th><th>iBroadcast</th></tr>
    <tr><td>AC3_Farewell</td><td>AC</td><td>Music</td><td>{GOOD}</td></tr>
    <tr><td>AC4_HighSeas</td><td>AC</td><td>Music</td><td>{GOOD}</td></tr>
    <tr><td>BabyDollsKill</td><td></td><td>Music</td><td>{GOOD}</td></tr>
    <tr><td>Bond_Spectre_SnowPlane</td><td>Bond</td><td>Music</td><td>{GOOD}</td></tr>
    <tr class="on"><td>Hearts2Hearts_Rude</td><td>Heart2Hearts</td><td>Music</td><td>{WARN}</td></tr>
    <tr><td>Dune_WormRide</td><td>Dune</td><td>Music</td><td>{GOOD}</td></tr>
   </table>
  </div>
  <div class="insp">
   <h4>Hearts2Hearts_Rude</h4><div class="sub">Heart2Hearts</div>
   <dl class="kv"><dt>File</dt><dd>Hearts2Hearts_Rude.mp3</dd><dt>Folder</dt><dd>~/Music</dd><dt>Format</dt><dd>MP3</dd></dl>
   <div class="note"><span class="st warn"><i>!</i></span> iBroadcast lists this song under the album Hearts2Hearts.</div>
   <span class="btn pri">Use iBroadcast Name</span><br>
   <span class="btn">Rename</span><span class="btn">Show in Finder</span><span class="btn">Delete…</span>
  </div>
 </div>
</div>""", "The iBroadcast column shows each song's state as an icon with a label. The inspector offers Use iBroadcast Name because iBroadcast lists the selected song under a different album.", wide=True)

FIG_MENU = fig(7, f"""
<div class="pair">
 <div class="stage" style="width:260px;height:180px">
  <div class="mbar"><span class="me">♫</span><span>Wi-Fi</span><span>Sun 9:41</span></div>
  <div class="ctx" style="left:40px;top:28px">
   <div class="hl">Open Magpie<span class="k">⌘O</span></div>
   <div class="dim">No downloads running</div><hr>
   <div>Settings…<span class="k">⌘,</span></div><hr><div>Quit Magpie<span class="k">⌘Q</span></div>
  </div>
 </div>
 <div class="win set">
  <div class="tbar" style="height:28px">{DOTS}<span class="ttl" style="margin:0 auto">Downloads</span></div>
  <div class="tabs"><span class="on">⤓<br>Downloads</span><span>☁<br>iBroadcast</span></div>
  <div class="form">
   <div class="r">Audio downloads:</div><div><span class="sel">★ Music <span>▾</span></span></div>
   <div class="r">Video downloads:</div><div><span class="sel">▶ Movies <span>▾</span></span></div>
   <div class="help">Each stash can still choose another folder from the Stash menu.</div>
   <div class="r">Start at login:</div><div>☑</div>
  </div>
 </div>
</div>""", "Left, the menu from the menu bar icon. Right, the Downloads pane of Settings.")


BODY = f"""
<h1>A Magpie desktop app that manages the library folders and keeps iBroadcast matching the songs in them</h1>

<h2>Today, Magpie saves every audio stash to one folder, and three Claude skills keep iBroadcast matching it</h2>
<p><code>config.json</code> sets <code>audio_dir</code> to <code>~/Music</code> for audio stashes and <code>video_dir</code> to <code>~/Movies</code> for video stashes. The server rereads the file for every stash ({a(GH+'magpie_server.py#L192-L222','load_config')}). <code>~/Music</code> holds 524 MP3s, 3,168 MB in total, and iBroadcast lists the same songs.</p>
<p>Magpie sets two tags, title and album, both from the file name. The whole name becomes the title, and the part before the first underscore becomes the album, with an alias table that maps prefixes such as AC2 and AC3 to AC ({a(GH+'magpie_tags.py#L31-L48','parse_name')}). This gives the files 106 albums.</p>
<p>After a stash, files are renamed or deleted in Finder. The skills then update iBroadcast: <code>/musicdiff</code> compares, <code>/musicsync</code> fixes the differences, and <code>/musicdedupe</code> deletes the old copies that a fix leaves in iBroadcast.</p>
<p>For example, <code>Heart2Hearts_Rude</code> was stashed with the group's name misspelled. It was later renamed in Finder to <code>Hearts2Hearts_Rude.mp3</code>.</p>

<h2>A rename or delete on the Mac does not change iBroadcast</h2>
<p>The Finder rename changed only the file name. The file's tags still say title <code>Heart2Hearts_Rude</code> and album <code>Heart2Hearts</code>. iBroadcast shows <code>Hearts2Hearts_Rude</code> only because its title and album were also edited by hand in iBroadcast.</p>
<p>Running <code>/musicdiff</code> on <code>~/Music</code> today finds 474 songs that match, 10 changed in iBroadcast since upload, and 40 retagged on the Mac after upload. Of those 50 differences, 46 differ only in track number. The other four are renames, and each one changes the album: Equalizer2 to Equalizer, Heart2Hearts to Hearts2Hearts, no album to Marvel, and AC4 to AC.</p>
<p>The skills fix a changed file by uploading it again, and iBroadcast keeps the old copy. <code>/musicdedupe</code> then deletes the old copy, and its plays with it. The <code>plays</code> field in today's iBroadcast library download shows 257 songs with 680 plays between them.</p>
<p>Every audio stash saves to the one folder in <code>audio_dir</code>. Choosing a different folder means editing <code>config.json</code> by hand.</p>

<h2>Magpie does not store each file's iBroadcast track id, and its login has no permission to edit the library</h2>
<p>iBroadcast stores no file path for a track, and its checksum list has no track ids ({a(GH+'magpie_ibroadcast.py#L332-L339','library_md5s')}). Magpie keeps only a list of the checksums and names it uploaded ({a(GH+'magpie_ibroadcast.py#L369-L423','load_sent and record_uploaded_names')}). Every comparison therefore pairs files with tracks again, by checksum first and then by title and exact size ({a(GH+'magpie_ibroadcast.py#L443-L456','in_library')}).</p>
<p>A renamed or retagged file has a different checksum or title from the one it was uploaded with. The comparison treats it as a new song, so the skills can fix it only with a new upload.</p>
<p>Magpie's iBroadcast login has two permissions: read the account, and upload ({a(GH+'magpie_ibroadcast.py#L39','SCOPES')}). Changing a title in place needs the separate "Edit your music library" permission, which Magpie does not request.</p>
<p>Magpie keeps no list of folders either. <code>config.json</code> holds one audio folder and one video folder. Each job keeps its saved path only inside its last progress message ({a(GH+'magpie_jobs.py#L58-L70','jobs table')}).</p>

<h2>Most of the parts already exist, in Magpie and in open-source projects</h2>
<h3>In Magpie</h3>
<ul>
<li>The download queue, settings and tagging are in {a(GH+'magpie_server.py','magpie_server.py')}, {a(GH+'magpie_jobs.py','magpie_jobs.py')} and {a(GH+'magpie_tags.py','magpie_tags.py')}. {a(GH+'magpie_tags.py#L100-L116','set_tags')} rewrites tags without re-encoding the audio.</li>
<li>{a(GH+'magpie_ibroadcast.py','magpie_ibroadcast.py')} signs in, uploads, and waits until the iBroadcast library lists each upload. While it waits, it finds the new song in the library by title and size ({a(GH+'magpie_ibroadcast.py#L489-L509','wait_until_listed')}).</li>
<li>The <code>/musicdiff</code> script pairs files with tracks ({a(SK+'musicdiff/musicdiff.py','musicdiff.py')}). The <code>/musicdedupe</code> script deletes in iBroadcast by trashing tracks, emptying the trash with the same ids, and downloading the library to confirm ({a(SK+'musicdedupe/musicdedupe.py','musicdedupe.py')}).</li>
</ul>
<h3>In iBroadcast's web editor</h3>
<ul>
<li>An <code>update_track</code> request, which is not in the public API, changes a track's title, track number, year and genre by its track id, for up to 500 tracks at once. With <code>album_id</code> and <code>album</code> it moves a track into an existing album. Tagcast (MIT) copied the request from iBroadcast's editor and confirms each edit by downloading the library afterwards ({a(TC+'library.py','library.py')}, {a(TC+'album_merge.py','album_merge.py')}).</li>
<li>A <code>status</code> request returns <code>lastmodified</code>, a timestamp that changes with every library edit. Downloading the whole library takes 1.0 s.</li>
</ul>
<h3>Open-source libraries</h3>
<ul>
<li>{a('https://beets.readthedocs.io/en/stable/dev/library.html','beets')} (MIT) keeps a music library in SQLite and can add files where they are without moving or rewriting them. It stores extra fields per song and sends an event when a song is moved or removed. {a('https://github.com/ctrueden/beets-ibroadcast','beets-ibroadcast')} (Unlicense) uses it to store each song's iBroadcast track id.</li>
<li>{a('https://python-watchdog.readthedocs.io/','watchdog')} (Apache-2.0) reports changes in a folder through macOS FSEvents. {a('https://github.com/arsenetar/send2trash','send2trash')} (BSD) moves a file to the Trash on macOS, Windows and Linux.</li>
<li>Tauri 2's {a('https://v2.tauri.app/plugin/','official plugins')} cover the menu bar icon, starting at login, <code>magpie://</code> links, a single running copy, folder pickers, Show in Finder, window size, notifications and updates.</li>
<li>{a('https://ui.shadcn.com/docs','shadcn/ui')} (MIT) supplies buttons, menus, dialogs and fields as source files. {a('https://react-aria.adobe.com/Table','React Aria Components')} (Apache-2.0) supplies a table with column sorting and resizing, Finder-style keyboard selection, and row virtualization.</li>
</ul>
<h3>Patterns from other apps</h3>
<ul>
<li>Finder renames with Return and moves a file to the Trash with ⌘⌫. Apple Music separates removing a song from the library from moving its file to the Trash. Dropbox shows a sync icon on every file and a summary icon on its folder.</li>
<li>MusicBrainz Picard shows the old and new value side by side before it writes. Chrome's download setting is one folder with a Change… button.</li>
<li>Apple's {a('https://developer.apple.com/design/human-interface-guidelines/sidebars','guidelines')} ask for a sidebar of at most two levels and an inspector that shows the selected item. They put status next to the item it describes ({a(HIG+'feedback','feedback')}).</li><li>Under the same guidelines, an action that can be undone gets no alert, and an action that permanently deletes data gets one ({a(HIG+'alerts','alerts')}). A menu bar icon opens a menu, not a popover ({a(HIG+'the-menu-bar','menu bar')}).</li>
</ul>

<h2>Step 1. Keep a list of library folders, with one default for audio and one for video</h2>
<p>Add <code>library_folders</code> to <code>config.json</code>. The server fills it once from <code>audio_dir</code>, <code>video_dir</code> and the folder of every saved path in the job database. It does not search the disk, because a search of the home folder also finds about 730 MP3s of tour narration in <code>~/git/ondoway</code>.</p>
<p><code>audio_dir</code> and <code>video_dir</code> stay the defaults, so a stash that names no folder saves where it does today. New endpoints list the folders, add one, take one off the list, and set either default. Taking a folder off the list never deletes its files.</p>
<p>A folder that is missing, such as one on an unplugged drive, stays on the list and is marked missing. Its songs keep their iBroadcast pairing until the folder returns or the songs are deleted.</p>
{FIG_FOLDERS}
{code(a(GH+'magpie_server.py#L192-L245','load_config, ensure_config_file'), a(GH+'magpie_jobs.py#L121-L138','add_message'))}
{test('A job saved into a playlist subfolder adds its parent folder to the list once. A folder renamed on disk shows as missing and stays on the list. Setting the audio default to a folder that is not on the list is refused.')}

<h2>Step 2. Let each stash choose its folder from the Stash menu</h2>
<p><code>POST /jobs</code> accepts an optional <code>folder</code>, which must be on the library list. The stash saves there instead of the default, and a playlist still gets its own subfolder inside it.</p>
<p>The format menu on the Stash and Stash Playlist buttons gets a Save to section that lists the library folders and marks the default. Its items get the same hover shading and current-choice colour as the format items, and a click outside closes the menu as it does today.</p>
<p>The choice applies to one stash and is not stored, so the next stash starts from the default again. The userscript still stores only <code>magpie-format</code> and <code>magpie-playlist-format</code> ({a(GH+'magpie.user.js#L31-L33','getFormat')}).</p>
{FIG_POPOVER}
{code(a(GH+'magpie_server.py#L632-L669','_read_stash_request'), a(GH+'magpie_server.py#L754-L790','run_stash'), a(GH+'magpie.user.js#L643-L696','showFormatPopover'), a(GH+'magpie.user.js#L292-L346','stashViaServer'))}
{test('A stash sent with a folder that is not on the list is refused with HTTP 400 and downloads nothing. An MP3 stash sent to Movies is saved in Movies. Both buttons list the same folders as the server.')}

<h2>Step 3. Index every song with beets, without moving any file</h2>
<p>Bundle beets in the server and open a beets library database next to the job database. When the server starts, it adds every audio file in the library folders as a standalone song, with no autotagging, copying, moving or tag writing. Each song gets three extra fields: its folder, its iBroadcast track id, and its pairing state.</p>
<p>watchdog watches the library folders. A new file is added, a deleted file is marked missing, and a file renamed in Finder updates the path of its existing entry.</p>
<p>After each stash the server adds the new file at once. The app shows songs from the index and does not read every file, which takes 4.4 s in <code>/musicdiff</code>.</p>
{code('new <code>magpie_library.py</code>', a(GH+'magpie_server.py#L754-L810','run_stash'))}
{test('Indexing a folder of three files creates three songs and leaves every file byte-for-byte unchanged. Renaming one of them in the folder changes its path and does not add a fourth song.')}

<h2>Step 4. Pair each file with its iBroadcast track once, and store the track id</h2>
<p>Move the <code>/musicdiff</code> pairing into the server and run it once: checksum first, then title and exact size, then title alone, with each track paired to one file at most. Store the paired track id on the beets entry.</p>
<p>For later stashes, change <code>wait_until_listed</code> to return the id of the track it finds, and store that id. The server then does not need to parse an id out of iBroadcast's upload response.</p>
<p>From then on every comparison is by track id. A renamed or retagged file stays paired with its track.</p>
{code(a(SK+'musicdiff/musicdiff.py','musicdiff.diff'), a(GH+'magpie_ibroadcast.py#L426-L456','_listed_tracks, in_library'), a(GH+'magpie_ibroadcast.py#L516-L582','backup'))}
{test('After pairing, every file that matches, changed in iBroadcast, or changed on the Mac holds the id of its track, and no two files hold the same id. A stash whose upload is confirmed stores the id of the newly listed track.')}

<h2>Step 5. Ask iBroadcast once for permission to edit the library</h2>
<p>Add <code>user.library:read</code> and <code>user.library:write</code> to <code>SCOPES</code>. The app shows the sign-in code and link in a window and fetches a new code when the old one expires, as <code>make ibroadcast-login</code> does.</p>
<p>Before relying on edits, change one song's title, download the library, and check the title. Then move that song into an existing album and then into a new album name, and check each move the same way. iBroadcast's editor moves tracks into existing albums, but a new album name is untested.</p>
<p>If iBroadcast refuses a new album name, a rename that needs a new album uploads the renamed file and deletes the old track. In that case the app warns before the rename that the old track's plays will be lost.</p>
{code(a(GH+'magpie_ibroadcast.py#L39','SCOPES'), a(GH+'magpie_ibroadcast.py#L597-L639','login_cli'), a(TC+'library.py','write_requests'))}
{test('With the new permissions, a title change on one track appears in the next library download under the same track id with the same play count. Trashing and emptying the trash still work.')}

<h2>Step 6. Rename a song on the Mac and in iBroadcast in one action</h2>
<p>The server cleans the new name with <code>sanitize</code> and derives the title and album with <code>parse_name</code> and the alias table. It renames the file and rewrites its title and album tags with <code>set_tags</code>.</p>
<p>It then sends <code>update_track</code> for the track id with the new title, plus <code>album_id</code> and <code>album</code> when the album changes. The song shows a spinner until a library download shows the change.</p>
<p>Undo renames the song back the same way. A name already used by another file in the folder is refused before anything changes.</p>
{FIG_RENAME}
{code(a(GH+'magpie_server.py#L323-L347','sanitize'), a(GH+'magpie_tags.py#L31-L48','parse_name'), a(GH+'magpie_tags.py#L100-L116','set_tags'))}
{test('Renaming a test song from Heart2Hearts_Rude to Hearts2Hearts_Rude renames the file and writes its title and album tags. The next library download shows the new title and the Hearts2Hearts album on the same track id, with its play count unchanged. Undo restores both names.')}

<h2>Step 7. Delete a song from the Mac and from iBroadcast in one action</h2>
<p>The server moves the file to the Trash with send2trash, then sends <code>trash</code> and <code>empty_trash</code> with the track id, as <code>/musicdedupe</code> does. It downloads the library to confirm the id is gone, then removes the beets entry.</p>
<p>If a request to iBroadcast fails, the song stays listed as Failed with a Retry button. The file is already in the Trash and can be put back from there.</p>
<p>Emptying iBroadcast's trash cannot be undone, so the app shows an alert first. The alert names the song and says that the file goes to the Trash and that iBroadcast permanently deletes its copy and its plays.</p>
{FIG_DELETE}
{code(a(SK+'musicdedupe/musicdedupe.py','musicdedupe api, main'), 'new delete in <code>magpie_library.py</code>')}
{test('Deleting a paired song moves its file to the Trash, and the next library download does not list its track id. When the empty-trash request fails, the song stays listed as Failed, and Retry finishes the delete.')}

<h2>Step 8. Show changes made outside the app in a Sync view</h2>
<p>Changes can still happen in Finder or in iBroadcast's web player. The server asks iBroadcast for <code>lastmodified</code> when the app opens and every 5 minutes after, and downloads the library only when it has changed. watchdog reports Finder changes as they happen.</p>
<p>The Sync view compares by track id and puts each difference in one of these groups, each with one action:</p>
<ul>
<li><b>Renamed in iBroadcast:</b> Use iBroadcast Names renames and retags the file, with no upload.</li>
<li><b>Changed on this Mac:</b> Send to iBroadcast sends <code>update_track</code>.</li>
<li><b>Not in iBroadcast:</b> Upload.</li>
<li><b>Only in iBroadcast:</b> Delete from iBroadcast.</li>
<li><b>File missing:</b> Locate… or Delete from iBroadcast.</li>
</ul>
<p>Track numbers are left out of the comparison by default, because Magpie does not write them and the library is sorted by title. A setting in the iBroadcast pane of Settings includes them.</p>
{FIG_SYNC}
{code(a(SK+'musicdiff/musicdiff.py','musicdiff groups'), a(SK+'musicsync/musicsync.py','musicsync actions'))}
{test('Editing a title in iBroadcast’s web player puts the song under Renamed in iBroadcast at the next check, and Use iBroadcast Names makes the file name match. A song whose only difference is its track number is not listed.')}

<h2>Step 9. Build the app window and bundle the existing server in it</h2>
<p>The app uses Tauri 2 and bundles the server as a PyInstaller folder build. A one-file build runs as two processes, and Tauri stops only one of them when the app quits ({a('https://github.com/tauri-apps/tauri/issues/11686','tauri#11686')}). The server keeps port 7865, because the Stash button sends its requests there.</p>
<p>The app uses the tray, autostart, deep-link, single-instance, dialog, opener, window-state and notification plugins. Autostart replaces the LaunchAgent that <code>make install</code> writes today.</p>
<p>The window uses the standard macOS layout: a translucent sidebar, the song table, and an inspector for the selected song. It uses the system font, the overlay title bar and the sidebar window effect.</p>
{FIG_WINDOW}
<p>Return renames, ⌘⌫ deletes, ⌘Z undoes a rename, ⌘F searches and ⌘I shows the inspector. Every toolbar button also appears in the menu bar.</p>
<p>The menu bar icon opens a menu with Open Magpie, the running downloads, Settings… and Quit. Settings has two panes: Downloads, with the two defaults and start at login, and iBroadcast, with the account, Sign In Again, and the track-number setting.</p>
{FIG_MENU}
{code(a('https://v2.tauri.app/plugin/','Tauri plugins'), a('https://v2.tauri.app/develop/sidecar/','sidecar'), a('https://ui.shadcn.com/docs','shadcn/ui'), a('https://react-aria.adobe.com/Table','React Aria Table'))}
{test('Playwright runs the screens in a browser against a server that indexes a test folder. The table lists every file, clicking Album sorts AC before Bond, Return on a row opens its name for editing, and ⌘⌫ opens the delete alert.')}

<h2>Step 10. Remove the music skills and the LaunchAgent</h2>
<p>Once Steps 6 to 8 are live, delete <code>.claude/skills/musicdiff</code>, <code>musicsync</code> and <code>musicdedupe</code>. Their pairing code is then in <code>magpie_library.py</code>. The app deletes the old track itself whenever it re-uploads a file, so no old copies are left for <code>/musicdedupe</code>.</p>
<p>Remove <code>make install</code>, <code>make uninstall</code> and the LaunchAgent once the app starts at login.</p>
{code(a(SK+'musicdiff/SKILL.md','musicdiff'), a(SK+'musicsync/SKILL.md','musicsync'), a(SK+'musicdedupe/SKILL.md','musicdedupe'), a(GH+'Makefile','Makefile'))}
{test('With the skills gone, <code>make test</code> passes, and the Sync view shows the same differences as a final run of <code>/musicdiff</code>, apart from track numbers.')}

<h2>Roll out in this order</h2>
<ol>
<li>Ship Steps 1 and 2. Restart the server, raise the userscript's <code>@version</code>, reload a YouTube page, and check the server log for the request that lists folders.</li>
<li>Ship Steps 3 and 4 and run the pairing once. Nothing is written to iBroadcast yet.</li>
<li>Sign in again with the new permissions. Change one song's title, then move it into an existing album and into a new album name, checking each in a library download.</li>
<li>Ship Steps 6, 7 and 8 in the server, with their tests against the stand-in iBroadcast.</li>
<li>Build and install the app, then run <code>make uninstall</code> to remove the LaunchAgent.</li>
<li>In the Sync view, apply Use iBroadcast Names to the songs renamed in iBroadcast. This writes only local files.</li>
<li>Rename one song and undo it, then delete one song stashed for the test.</li>
<li>Remove the skills.</li>
</ol>

<h2>What to expect</h2>
<p>Pairing gives every file a track id, because every file is in iBroadcast and every track has a file. The first Sync view lists only the renames, because track numbers are left out.</p>
<p>Resolving them changes no audio and uploads nothing, so every play stays on its track. No later rename or delete leaves a second copy in iBroadcast, unless a rename needs a new album and iBroadcast refuses new album names.</p>
<p>The folder list starts with two entries: <code>~/Music</code> for audio and <code>~/Movies</code> for video. Each check for iBroadcast changes is one <code>status</code> request, plus a library download when the library changed.</p>
"""

HTML = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Magpie library app plan</title><style>{CSS}</style></head>
<body><main>{BODY}</main></body></html>
"""

out = Path(__file__).with_name("index.html")
out.write_text(HTML, encoding="utf-8")
print(f"wrote {out} ({len(HTML):,} bytes)")
