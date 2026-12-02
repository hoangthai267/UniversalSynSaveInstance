-- loops with no exit (worker loops); cut short with error() so the fixture terminates
local n, state = 0, { unlocked = nil }
local function step()
	n = n + 1
	if n > 6 then error("stop") end
	if n == 3 then state.unlocked = { ok = true } end
end
local ok, err = pcall(function()
	while true do
		step()
		if state then
			local s = state.unlocked
			local open = false
			if s ~= nil then open = s.ok end
			if open then print("open", n) end
		end
	end
end)
print(ok, string.find(tostring(err), "stop") ~= nil)
