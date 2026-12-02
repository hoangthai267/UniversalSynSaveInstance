local log = {}
local function L(s) table.insert(log, s) return s end
local t = {}
t[L("k")] = L("v")
local x = {L("a"), L("b"), k = L("c"), L("d")}
print(table.concat(log, " "))
local self = {}
self = {self, 1}
print(#self)
local u = {}
u = {u = u}
print(u.u == nil)
