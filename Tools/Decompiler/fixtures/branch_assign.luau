local function pick(c)
	local x
	if c then x = 1 else x = 2 end
	print(x)
	local y = 0
	if c == "big" then y = y + 10 end
	return x + y
end
print(pick(true), pick(false), pick("big"))
