local x = 1
local f = function() return x end
x = 2
print(f())
