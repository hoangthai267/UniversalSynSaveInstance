local t = {}
local function f() t.x = (t.x or 0) + 1; return t.x end
t.x = 10
local a = t.x
local b = f()
print(a, b)
local g = setmetatable({}, {__index = function(_, k) print("idx", k) return 1 end})
local p = g.a
local q = g.b
print(q, p)
