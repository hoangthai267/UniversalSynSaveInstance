local t = {n = 1}
local function g() t = {n = 5} end
local a = t.n
local tt = t
g()
print(a, tt.n)
