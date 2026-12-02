local name = "world"
print("hello " .. name .. "!")
print("tab\tquote\"back\slash", 'single \'q\'', "nl\nend")
print(("x"):rep(3), #"\0\1\2", #"\u{1F600}")
local n = 5
print("n=" .. n .. ", half=" .. n / 2)
print(string.byte("\255"), "Xin chào")
