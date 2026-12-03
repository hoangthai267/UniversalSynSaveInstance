> [!IMPORTANT]
> Independent, unofficial project. Not affiliated with, endorsed by, or officially connected to Roblox Corporation. "Luau" is a trademark of Roblox Corporation.
<p align="center">
  <img height="300px" style="margin: 0; padding: 0" src=".moonwave/static/logo.png" />
</p>

# Loadstring

```lua
local Params = {
 RepoURL = "https://raw.githubusercontent.com/hoangthai267/UniversalSynSaveInstance/master/",
 SSI = "saveinstance",
}
local synsaveinstance = loadstring(game:HttpGet(Params.RepoURL .. Params.SSI .. ".luau", true), Params.SSI)()
local Options = {} -- Documentation here https://git.qilk.de/misc/UniversalSynSaveInstance/src/branch/gh-pages/search-doc.json
synsaveinstance(Options)
```

# Universal Syn Save Instance

Or shortly USSI, a project aimed at resurrecting saveinstance function from Synapse X.<br />
Reason: Many tools fail miserably at providing good user experience when it comes to tinkering with saving instances.

# Offline Decompiler

`Tools/Decompiler` turns dumped Luau bytecode into readable source on your PC, with no decompiler service needed. It needs Python 3.13 or later and nothing else.

**1. Dump the bytecode in game.** Run this in your executor. It writes one `.luauc` file per client script to `workspace/BytecodeDump/`, plus `_manifest.jsonl`, which records each script's place in the game tree and its class.

```lua
local folder = "BytecodeDump"
local HttpService = game:GetService("HttpService")
makefolder(folder)
writefile(folder .. "/_progress.txt", "")
writefile(folder .. "/_manifest.jsonl", "")

-- Workspace is skipped because big maps crash the walk. Remove it from this list
-- to also dump scripts in Workspace (characters, tools, map scripts).
local skip = { CoreGui = true, CorePackages = true, CoreScripts = true, Workspace = true }
local seen, n, dup, fail, visited = {}, 0, 0, 0, 0

local function dump(s)
	if s:IsA("LocalScript") or s:IsA("ModuleScript") or (s:IsA("Script") and s.RunContext == Enum.RunContext.Client) then
		local full = s:GetFullName()
		appendfile(folder .. "/_progress.txt", full .. "\n")
		local ok, bc = pcall(getscriptbytecode, s)
		if ok and bc and bc ~= "" then
			if seen[bc] then
				dup += 1
			else
				seen[bc] = true
				n += 1
				local file = ("%04d_%s.luauc"):format(n, full:gsub("[^%w%._%-]", "_"):sub(1, 150))
				writefile(folder .. "/" .. file, bc)
				local path, x = {}, s
				while x and x ~= game do
					table.insert(path, 1, x.Name)
					x = x.Parent
				end
				appendfile(folder .. "/_manifest.jsonl",
					HttpService:JSONEncode({ file = file, path = path, class = s.ClassName }) .. "\n")
			end
		else
			fail += 1
		end
	end
end

-- Walk one service at a time with our own stack instead of game:GetDescendants(),
-- which builds one huge list of every instance and can crash big games.
for _, service in ipairs(game:GetChildren()) do
	if not skip[service.Name] then
		local stack = { service }
		while #stack > 0 do
			local inst = table.remove(stack)
			visited += 1
			if visited % 500 == 0 then task.wait() end
			if not pcall(dump, inst) then fail += 1 end
			local ok, children = pcall(inst.GetChildren, inst)
			if ok then
				for _, child in ipairs(children) do
					table.insert(stack, child)
				end
			end
		end
	end
end
print(("[BytecodeDump] unique=%d duplicates=%d failed=%d"):format(n, dup, fail))
```

The script walks the game one service at a time and pauses every 500 instances, so it never holds a list of every instance in memory. If the game still crashes during the dump, the last line of `_progress.txt` names the script that caused it. Skip that script and run the dump again.

**2. Decompile on your PC.** Copy the `BytecodeDump` folder next to this repo, then run:

```
python Tools/Decompiler/cli.py BytecodeDump
```

The output goes to `BytecodeDump_decompiled/`, with one `.luau` file per script and a `_summary.txt`. A run over about 2400 scripts takes about 25 seconds. More options:

- `--layout rojo`: write each script at its place in the game tree, in Rojo's file naming, plus a `default.project.json` (details below)
- `-o <folder>`: choose the output folder
- `--only "*Controller*"`: decompile only the scripts whose names match
- `--disasm`: also write the readable bytecode next to each script

**Rojo layout.** `--layout rojo` turns the flat list into the game's tree:

```
python Tools/Decompiler/cli.py BytecodeDump --layout rojo
```

```
BytecodeDump_decompiled/
  default.project.json
  ReplicatedStorage/Shared/Util/init.luau        -- ModuleScript with child scripts
  ReplicatedStorage/Shared/Util/Child.luau
  StarterPlayer/StarterPlayerScripts/Main.client.luau
  Workspace/Door/Script.server.luau
```

File paths match `require` paths, which makes the code easier to navigate, for you, for AI agents, and for tools like luau-lsp. This needs the `_manifest.jsonl` from the dump script above. Dumps made with an older dump script work only with the default flat layout.

You can also pass a single `.luauc` file, a base64 file, or a `decompile_requests.txt` log of decompile requests.

See [Tools/Decompiler/README.md](Tools/Decompiler/README.md) for what the output means, how to run the tests, and the known limits. Both `BytecodeDump/` and `*_decompiled/` are gitignored, so game code stays out of the repo.

# Documentation

[Documentation]

# TO-DOs

- [x] Look into adding support for Binary Format Output (rbxl/rbxm)
- [ ] Add table.clone instead {} in some cases if possible
- [x] Support for Model files:
  - [x] rbxmx (xml)
  - [x] rbxm (binary)
- [x] Implement [Luau Syntax] (important for performance!):
  - [x] Compound Operators
  - [x] Avoid using `next`, `ipairs` & `pairs`
  - [x] ~~Interpolated strings instead of concat~~ Slower
  - [ ] Type-checking (😩🙀)
  - [ ] ~~`if-then-else` expressions~~ No reason to
  - [ ] Floor division

- [x] Speed things up as much as possible
  - Requires benchmarks
- [x] Support for as many [KRNL-like saveinstance Options] & [UNC]:
  - Change mode to invalid mode like "custom" if you only want to save ExtraInstances
  * [x] Decompile (! This takes priority over OPTIONS.noscripts if set !)
  * [x] DecompileIgnore
  * [x] DecompileTimeout (! This takes priority over OPTIONS.timeout if set !)
  * [x] ExtraInstances
  * [x] FilePath
  * [x] IgnoreDefaultProps
  * [x] IsolateStarterPlayer
  * [x] NilInstances
  * [x] Object (for .rbxmx files)
  * [x] RemovePlayerCharacters
  * [x] SavePlayers
  * [x] ShowStatus
    - [x] ~~Add Drawing Library support for ShowStatus~~ Can't reliably test if it's working on a tool
  * [x] IsolatePlayerGui (same as IsolateLocalPlayer)
  * [x] Callback
  * [x] CopyToClipboard/Clipboard
  * [x] Binary (rbxl/rbxm)
- [x] ~~Remove buffersize, savebuffer & so on for sake of performance by concatenating <Item> strings to total string then writing it to file (no extra steps like table.concat)~~ table.concat proved faster in the case of huge amount of concatenations
  - Test table.concat vs string ..= with a full buffer (this benchmark differs per usecase)
- [ ] Add Option to restart saveinstance from the point that it crashed on (perhaps by skipping)
- [ ] Maybe modes should do more than just determining the list of instances to save, like changing IgnoreDefaultProperties to false if mode is "full" for example
- [x] Add Lua & Luau versions instead of merged (WARNING: LUAU MIGHT BE MORE UPDATED THAN LUA VERSION, lua version exists just for the sake of old & bad tools, ask devs of your tools to support luau as its latest & greatest)
- [x] ~~Add Support for multiple Instances to be saved as a model~~ IsModel = true & ExtraInstances
- [x] ~~Force disable ParticleEmitters in case something like IgnorePropertiesOfNotScriptsOnScriptsMode is enabled (they stack in one place and create huge lag)~~ Not needed anymore it seems as empty FlipbookLayout breaks them which also results in no particles
- [ ] Be able to specify which special properties you want saved (to avoid saving all)

# Acknowledgments
> [!IMPORTANT]
> This document is based largely on the efforts of [@Anaminus] & [@Dekkonot], authors of the [Roblox Format Specifications]. Additional
resources include:
> 
> - [Syngp Synapse X Source code 2019][Synapse X Source 2019] for base saveinstance code (extended by [@mblouka] & [@Acrillis])
> - [Moon/LorekeeperZinnia][@LorekeeperZinnia] for being the original creator of saveinstance that was used in Synapse X, Elysian and many others. As well as being an inspiration for this project.
> - [Rojo Rbx Dom Xml] for being a fallback documentation in case something wasn't clear in the [Roblox Format Specifications]
> - [Roblox File Format] for a list of redirects of old/deprecated xml properties that still use the old tag values
> - [Roblox Client Tracker] for an extended & close to full JSON Api Dump (with hidden properties & default values)

\*\*\* View source code of this file for more credits

[Documentation]: https://git.qilk.de/misc/UniversalSynSaveInstance/src/branch/gh-pages/search-doc.json
[@Acrillis]: https://github.com/Acrillis
[@Anaminus]: https://github.com/Anaminus
[@Dekkonot]: https://github.com/Dekkonot
[@mblouka]: https://github.com/mblouka
[@LorekeeperZinnia]: https://github.com/LorekeeperZinnia
[saveinstance Options]: https://app.archbee.com/public/PREVIEW-2Jp4SDaAD4P1COFfx1p_t/PREVIEW-EtjA4sQe5zYUxIHwA6CqJ#mDB9D
[Rojo Rbx Dom Xml]: https://github.com/rojo-rbx/rbx-dom/blob/master/docs/xml.md
[Rojo Rbx Dom Binary]: https://github.com/rojo-rbx/rbx-dom/blob/master/docs/binary.md
[Luau Syntax]: https://luau-lang.org/syntax
[Rbx-Binary-Format]: https://github.com/Dekkonot/rbx-binary-format/blob/master/src/writer.lua
[Roblox Client Tracker]: https://github.com/MaximumADHD/Roblox-Client-Tracker
[Roblox File Format]: https://github.com/MaximumADHD/Roblox-File-Format
[Roblox Format Specifications]: https://github.com/RobloxAPI/spec/
[Roblox Format Specifications Binary]: https://github.com/RobloxAPI/spec/blob/master/formats/rbxl.md
[Synapse X Source 2019]: https://github.com/Acrillis/SynapseX
[UNC]: https://github.com/unified-naming-convention/NamingStandard/commit/613c1956b801ace54ba141dfc60842a16608b54f
