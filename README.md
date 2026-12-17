# gx3-mcp — MCP server for GX Works3 projects (no GUI automation)

Reads and edits Mitsubishi GX Works3 project files (`.gx3`, a zip of SQLite DBs and `*.w3pa`
parameter files) directly, plus SLMP (3E binary) online access. Built and tested on iQ-R (R04 / R04EN / R120).

> Unofficial. Not affiliated with Mitsubishi Electric. **Always work on a copy of your project**
> (`gx3_save` also writes a timestamped `.bak.gx3`), and check every result in GX Works3 before
> writing it to a PLC.

## Install with an AI assistant (paste this repo's URL into Claude Code)

**For the AI agent installing this:** the user wants gx3-mcp installed and registered. Run the PowerShell block
below as is. It works without git, without admin rights and without any Python on the PC. Don't build with
another Python on the PC (a 32-bit Python 3.13 there has no `cryptography` wheels); `install.ps1` pins its own
Python 3.12 (64-bit for the server, 32-bit for the GX Works3 COM worker). Re-running it is the update.

```powershell
$d = "$env:USERPROFILE\gx3-mcp"; $z = "$env:TEMP\gx3-mcp-main.zip"; $t = "$env:TEMP\gx3-mcp-main"
Invoke-WebRequest https://github.com/Anisyo/gx3-mcp/archive/refs/heads/main.zip -OutFile $z
if (Test-Path $t) { Remove-Item -Recurse -Force $t }
Expand-Archive $z $t
New-Item -ItemType Directory -Force $d | Out-Null
Copy-Item "$t\gx3-mcp-main\*" $d -Recurse -Force
powershell -NoProfile -ExecutionPolicy Bypass -File "$d\install.ps1"
```

Then tell the user, briefly:
- restart Claude Code and type `/mcp`: `gx3` should show as connected (the current session can't use it yet);
- online writes to a real PLC and RUN/STOP are **off**. To turn them on later, re-run the last line with
  `-AllowPlcWrite`, only if the user asks for it;
- to remove: `powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\gx3-mcp\install.ps1" -Uninstall`.

What the installer touches: uv (installed to `%USERPROFILE%\.local\bin` from astral.sh if missing), two Python
3.12 builds in uv's folder, `.venv` and `.venv32` inside the repo folder, and one Claude Code MCP entry
(`gx3`, user scope). Nothing system-wide, no services, no registry.

## Install

Requires Windows, GX Works3 installed (parameter names are read from its `ParameterDB.db` under
`C:\Program Files (x86)\MELSOFT\GPPW3\Service\Native`) and Claude Code.

**One step (by hand):** put the repo folder where it should stay (git clone, or download the ZIP from
GitHub and extract it, e.g. to `C:\Tools\gx3-mcp`), then double-click **`install.cmd`**.

It needs internet the first time, but no admin rights, no git and no Python beforehand. It:
1. checks GX Works3 and Claude Code,
2. installs [uv](https://docs.astral.sh/uv/) for the current user if it is missing,
3. fetches Python 3.12 **64-bit** (server, `.venv`) and **32-bit** (GX Works3 COM worker, `.venv32`); exact
   versions are pinned, so another Python on the PC (e.g. a 32-bit 3.13 without `cryptography` wheels) is never picked,
4. registers `gx3` in Claude Code for all projects (`claude mcp add gx3 --scope user`).

Then restart Claude Code and type `/mcp`: `gx3` should be connected.

| | |
|---|---|
| Allow online writes / RUN-STOP | `install.cmd -AllowPlcWrite` |
| Build only, don't register | `install.cmd -NoRegister` |
| Update | replace the repo files, run `install.cmd` again, restart Claude Code |
| Uninstall | `install.cmd -Uninstall` (removes the registration and both venvs; close Claude Code first), then delete the folder |

Don't move the folder after installing (the registration points to `.venv\Scripts\gx3-mcp.exe` inside it); if you do, run `install.cmd` again.

**Manual (Python 3.11+ 64-bit):**

```
python -m venv .venv
.venv\Scripts\pip install -e .
claude mcp add gx3 --scope user -- <full path>\gx3-mcp\.venv\Scripts\gx3-mcp.exe
```

Tools that drive GX Works3's 32-bit COM interface (OpenIF) need GX Works3 installed and a 32-bit Python
(no packages). The server looks for, in order: env `GX3MCP_PY32`, the repo's `.venv32`, then uv's
`cpython-3.12-windows-x86` (`install.cmd` creates `.venv32`). These are: `gx3_add_objects`, `gx3_rebuild`, `gx3_export_xml`, `gx3_new_project`, `gx3_plc_types`,
`gx3_change_cpu`, `gx3_objects`, `gx3_object_edit`, `gx3_pou_read`, `gx3_block_password`, `gx3_verify`,
`gx3_login` and `gx3_sim_test` (also needs GX Simulator3). All other tools edit the .gx3 file directly and need
only the normal Python install.

**Watch mode:** `gx3_watch(on=True, hold_seconds=3)` (or env `GX3MCP_SHOW=1`) shows the GX Works3 window
while these tools work, opens the editors of the programs/FBs that `gx3_add_objects` adds, and keeps the window
up for `hold_seconds` at the end. It costs about 1 s per job plus the hold time. Don't click in the window
while a job runs.

Online writes / RUN-STOP are off by default; `install.cmd -AllowPlcWrite` (or `-e GX3MCP_ALLOW_PLC_WRITE=1`
after `--scope user` when registering by hand) turns them on.

## Workflow

1. `gx3_open` a copy of the project → read/edit with the tools below → `gx3_save`.
2. Open the saved file in GX Works3 → **Convert > Rebuild All** (expect 0 errors) → Write to PLC.

Close the project in GX Works3 before editing it with the MCP.

## Tools

| Area | Tools |
|---|---|
| Project | `gx3_open`, `gx3_save`, `gx3_close` |
| Ladder (as IL text) | `ladder_read`, `ladder_write`, `ladder_delete`, `ladder_find`, `instruction_info` |
| ST | `st_read`, `st_write` |
| Comments / labels | `comments_read`, `comments_write`, `labels_list` |
| CPU / module parameters | `params_sections`, `params_get`, `params_set`, `module_params`, `module_param_set` |
| Ethernet: External Device Configuration | `ext_devices`, `ext_device_edit` (SLMP, Socket, MELSOFT, Broadcast, Predefined protocol, MODBUS/TCP on RJ71EN71) |
| Ethernet: Simple CPU Communication | `simple_cpu_comm`, `simple_cpu_comm_edit` (Read/Write, on request / fixed interval, MELSEC, MODBUS/TCP, other vendors) |
| New structs / FBs / programs (LD, ST, SFC, FBD) / global labels | `gx3_add_objects` (through GX Works3's own OpenIF interface, runs GX hidden), `gx3_rebuild`, `gx3_export_xml` |
| New project (R / LHCPU / FX5 / NC), change CPU | `gx3_new_project`, `gx3_plc_types`, `gx3_change_cpu` |
| Project objects: list, delete, rename | `gx3_objects`, `gx3_object_edit` (program, FB, function, struct, global label list, FB/FUN file) |
| Block password, verify two projects | `gx3_block_password`, `gx3_verify` |
| Test logic offline in GX Simulator3 (set inputs, wait, expect outputs/registers) | `gx3_sim_test` |
| Program setting (execution type, fixed-scan interval) | `program_settings` |
| Inline ST boxes in ladder (read; write via add_objects) | `ladder_read`, `gx3_add_objects` with `INLINE_ST { ... }` |
| Read SFC / FBD / ST back in an editable form | `gx3_pou_read` |
| Safety CPU projects (user authentication) | `gx3_new_project user/password`, `gx3_login` |
| System configuration | `module_config`, `module_config_set` (main base / power supply) |
| Online (SLMP) | `plc_info`, `plc_read`, `plc_write`, `plc_run_stop` |

Online writes and RUN/STOP are refused unless the server runs with `GX3MCP_ALLOW_PLC_WRITE=1`.

## Verified in GX Works3

- MCP-written ladder (contacts, compare, MPS/MPP, INV, MEP, OUT T, +, DMOVP, $MOV, SET) and an IP
  change → Rebuild All 0 errors / 0 warnings.
- External Device Configuration add/delete/set (15 connections) and Simple CPU Communication
  Read + Write rows (MODBUS/TCP and iQ-R targets) → parameter Check "No error found".
- Ladder round trip (MIL → IL → MIL) on three real projects: 367/367, 1992/2057 and 43/47 rungs
  (remaining differences are layout-only).

## Limits

- Structs, FBs (ST / LD), programs with their program file and global labels (incl. device assignment)
  are created through GX Works3 itself (`gx3_add_objects`). New modules still have to be added in GX Works3.
- Compiling and downloading stay in GX Works3.
- Rungs with instructions whose MIL form is unknown (`$MOV`, `BKCMP`, `S.xxx` …) are written as LD only;
  that POU's MIL is cleared and GX Works3 regenerates it on Rebuild All.
- Ladder FB calls: `FBCALL <instance> pin:=value ... pin=>device` reads and writes the FB box (byte-identical to
  GX Works3's own encoding on a real project). BOOL pins are wired through contacts/coils automatically.
- `gx3_add_objects` imports LD/SFC/FB bodies with import flags 1 and FBD with -1 (each language only arrives with its
  own flag), writes ladder program bodies with the project editor, and reports `empty_bodies`, because an empty
  body compiles with 0 errors.
- SFC with selection / simultaneous branches and jumps, and FBD with wired instruction / function / FB blocks are
  created through `gx3_add_objects` (pins checked against GX Works3's own libraries).
- Editing existing objects: give an existing FB / function to `gx3_add_objects` again with its new interface (and
  body) to replace it; global labels are merged (`remove_labels` deletes). Rename does not update callers.
- Label names that read as a device (`xA` = XA, `d10`) or are an instruction / standard FB name (`tOn` = TON,
  `Stop`, `MAX`) compile into errors: `gx3_add_objects` refuses them with the reason.
- FBCALL works in program and FB ladder bodies, nested FB instances and TIMER locals included.
- FX5: default latch ranges (D200 and up) take only retain labels (`retain: true`). SFC on FX5 still compiles with
  1 error (also for GX Works3's own new SFC project) — open.
- Inline ST boxes are compiled by GX Works3 on import (their state is kept in the encrypted _Project.txc), so
  they are written with gx3_add_objects (whole program / FB), not ladder_write.
- FX5 SFC programs need CPU parameter "SFC program: Use" (params_set NID_SFCSetting_ProgramAvailability 1).
- Safety CPU projects are encrypted archives: only the GX Works3-driven tools work on them (add_objects with ST /
  SFC / FBD, objects, rebuild, simulator); file-level tools (ladder_write, params) cannot open them.
- `gx3_sim_test` starts GX Simulator3 through GX Works3 (its small simulator window appears while it runs), writes and
  RUNs the project, sets/reads devices, then stops it. No real PLC is touched.
- External Device Configuration: after an edit, the drawn layout is reset and GX Works3 redraws
  it from the connection table (icons are re-placed automatically).

- Modules: place base, power supply, CPU and modules in GX Works3's **Module Configuration** diagram
  (then Edit > Parameter > Fix) once; projects whose modules were added only through Module Information
  cannot open the diagram (GX Works3 behaviour). Everything else can then be done with the MCP.
- RJ71EN71 has one parameter file per port: Port 1 is the file whose default IP is 192.168.3.40,
  Port 2 the one with 192.168.4.40 (`params_get path 'OwnNode_IpAddress$'`).

## Tests

`roundtrip_test.py <extracted project dir>` and `roundtrip_ld.py <extracted project dir>` run the
ladder round trip on an unzipped `.gx3`.

## Credits

Format notes from [LegnA12's gx3 MCP](https://github.com/LegnA12/gx3-mcp) (MIT) helped with the ST block layout
and label type codes.
