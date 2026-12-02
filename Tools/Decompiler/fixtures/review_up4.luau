local x = 1
local function f() return x end
x = 2
print(f(), x)
local count = 0
local function bump() count += 1 end
bump() bump()
print(count)
