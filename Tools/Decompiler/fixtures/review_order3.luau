local t = {a = 1}
local function f() t.a = 99 return 0 end
local p = t.a
local q = f()
print(q, p)
