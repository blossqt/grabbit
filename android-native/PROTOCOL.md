# How the native app talks to its downloader

The app (Kotlin) starts Python as a program of its own:
`<nativeLibraryDir>/libpythonbin.so <files>/python/app/native_main.py`. The two talk in two ways.

## Pipes: the service and Python

One JSON object a line. stdout is only for these; Python logs to stderr.

Python to Kotlin (stdout):
- `{"event":"ready","port":N,"secret":"..."}`: the socket below is open.
- `{"event":"show","title":s,"text":s,"percent":n,"seeding":b}`: be in the foreground with this
  notification. percent is 0..100, -1 unknown, -2 no bar.
- `{"event":"hide"}`: nothing is moving; leave the foreground.
- `{"event":"index","paths":[...]}`: tell Android's media index about these files.
- `{"event":"bye"}`: idle, ending by itself.

Kotlin to Python (stdin):
- `{"net":{"online":b,"unmetered":b}}`: sent at the start and whenever it changes.
- `{"foreground":b}`: what became of show or hide.
- end of file: the app is gone; save and stop.

## Socket: the window and Python

TCP on 127.0.0.1, one JSON object a line, as grabbit_mobile/wire.py. First `{"secret":s}`, answered
`{"ok":true,"boot":s}`. Until the secret is accepted the line may be 4 KB at most and must arrive
within 5 s, or Python hangs up. Then `{"id":n,"op":s,...}`, answered `{"id":n,"ok":true,"result":...}` or
`{"id":n,"ok":false,"error":s}`. Requests on one connection are answered in turn, so reading a
link uses a connection of its own; closing it means the answer is no longer wanted.

- `snapshot` `{after:n}`: `{boot, running, held, stats:{download_speed,upload_speed}, messages:[[n,level,text]],
  tasks:[{id,name,kind:"video|photo|torrent|file",state,status,progress,done,total,down_speed,up_speed,
  eta,seeds,connections,finished,error,thumbnail,added_at}]}`. level is "info" or "error". Numbers are never null.
- `read` `{url}`: `{id,url,title,about,failed,can_save_as_file,picture:{url,headers}|null,
  types:[[key,label]],type,qualities:[[key,label]],quality,containers:[[key,label]],container,
  audio:[[key,label]],audio_choice,audio_notes:{key:text},gif_note,
  pieces:[{place,kind:"video|photo|file",picture:{url,headers}|null,seconds}]}`
  A single video with a known end may offer type `image` and its `duration` in seconds.
- `preview` `{read:id, at:seconds}` returns a base64 JPEG for a time in [0, duration).
- `choose` `{read:id, choice:{type,quality,container,audio,pieces:[place]|null,as_file:b,frame_at,frame_format}, token:s}`: true.
  For `image`, frame_at uses the same seconds as preview and frame_format is png or jpg.
  `token` is new for each tap; a request sent again after a lost line carries the same one, and Python,
  which remembers the last 50 it has done, answers true without adding it twice.
- `forget` `{read:id}`: true
- `files` `{task:id}`: the paths of a finished download's files that are still there
- `pause`, `resume` `{ids}`, `remove` `{ids,delete_files}`: true
- `preferences` `{}`: `[{key,group,title,note,options:[[key,label]],value}]`, the settings the app shows,
  those of one group together. No options is a switch. `value` is always a string: an option's key, or
  "true"/"false" for a switch.
- `set_preference` `{key,value}`: saves one, has the running engine take it up, and answers the list as it
  then is. An unknown key or a value not on offer is an error. (Named apart from host.py's `settings`,
  which only reads again what another process saved.)
- `folder` `{}`: `{chosen,actual,name,default,writable}`: where downloads are saved. chosen is "" for the
  default; actual is where saves go now; name is actual for people ("Download/Grabbit", "SD card/Films").
- `set_folder` `{path}`: an absolute path under /storage, "" for the default; saves it and answers as
  `folder`. One that cannot be written is kept with writable false, and saves go to the default.
- `details` `{task}`: `{general:[[label,value]],files:[{name,path,size,done,openable}],
  peers:[{address,client,down,up,progress}],trackers:[[url,state]],log:[text]}`, all worded for people.
- `rename` `{task,name}`: `{name}`. A finished download of one file, not a torrent. The extension is kept, an
  existing file is never written over, and asking again for the name it has is no error.
- `ping`: boot

Python stops by itself after a minute with nothing to do and nobody asking.

## Environment Kotlin gives Python

`GRABBIT_FILES` (the app's files folder), `GRABBIT_CACHE`, `GRABBIT_LIB` (nativeLibraryDir),
`GRABBIT_EXTERNAL` (getExternalFilesDir), `PYTHONHOME` (`<files>/python`), `TMPDIR`, `HOME`,
`LD_LIBRARY_PATH` (nativeLibraryDir). The app's Python code is `<files>/python/app/`:
`native_main.py`, `native_host.py`, `grabbit/`, `grabbit_mobile/` (no Kivy parts), `packages/`
(yt-dlp and the rest), `gallery-dl/`.

## Downloading in pieces

`python/relay.py` stands between aria2 and the web, on 127.0.0.1 inside the Python program. No connection to
a server is asked for more than about 16 MB before a fresh one takes over, and one that crawls is replaced from
the exact byte: some networks (ships') slow each connection down after some 20 MB. yt-dlp's own downloader asks
for 10 MB at a time. Not in pieces: torrents, and servers that do not take ranges. The app sees none of this.
