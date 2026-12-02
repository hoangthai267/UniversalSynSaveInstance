local c = os.clock() > -1
local v
for i = 1, 3 do
  v = i
end
print(v)
local w
if c then
  w = 5
end
print(w)
local fs = {}
local z
for i = 1, 3 do
  z = i
  fs[i] = function() return z end
end
print(fs[1](), fs[3]())
local acc
do
  acc = 1
end
print(acc)
local q
while true do q = 7 break end
print(q)
