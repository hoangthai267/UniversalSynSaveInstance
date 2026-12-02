local a = {1, 2, 3}
local h = {x = 1, y = "two", [10] = true, ["with space"] = 4}
local m = {1, 2, k = "v", {nested = {deep = 5}}}
print(#a, a[1] + a[3], h.x, h.y, h[10], h["with space"])
print(m[1], m[2], m.k, m[3].nested.deep)
local list = {}
list[1] = "a"
list[#list + 1] = "b"
print(#list, list[2])
local keys = {["end"] = 1, ["and"] = 2}
print(keys["end"] + keys["and"])
local function mk(...) return {...} end
print(#mk(1, 2, 3, 4))
