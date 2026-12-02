local function classify(n)
	if n < 0 then
		return "neg"
	elseif n == 0 then
		return "zero"
	elseif n < 10 then
		return "small"
	else
		return "big"
	end
end
print(classify(-1), classify(0), classify(5), classify(50))
local function fact(n)
	if n <= 1 then return 1 end
	return n * fact(n - 1)
end
print(fact(5))
local x = tonumber("3")
if x > 2 then print("gt") end
if x > 5 then print("no") else print("else") end
if x == 3 then
	if x ~= 4 then print("nested") end
	print("after nested")
end
local s = "start"
if x then s = s .. "!" end
print(s)
