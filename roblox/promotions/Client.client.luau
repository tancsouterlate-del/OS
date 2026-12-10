-- Install in StarterPlayer > StarterPlayerScripts. UI only; no credentials here.
local Players = game:GetService("Players")
local remote = game:GetService("ReplicatedStorage"):WaitForChild("TanOSApplications")
local player = Players.LocalPlayer
local gui = Instance.new("ScreenGui")
gui.Name, gui.ResetOnSpawn = "MonarchApplications", false
gui.Parent = player:WaitForChild("PlayerGui")
local frame = Instance.new("ScrollingFrame")
frame.Size, frame.Position = UDim2.fromScale(0.7, 0.8), UDim2.fromScale(0.15, 0.1)
frame.BackgroundColor3 = Color3.fromRGB(28, 30, 35)
frame.AutomaticCanvasSize, frame.CanvasSize = Enum.AutomaticSize.Y, UDim2.new()
frame.Visible, frame.Parent = false, gui
local layout = Instance.new("UIListLayout")
layout.Padding, layout.Parent = UDim.new(0, 10), frame
local toggle = Instance.new("TextButton")
toggle.Text, toggle.Size, toggle.Position = "Applications", UDim2.fromOffset(150, 40), UDim2.fromOffset(15, 15)
toggle.Parent = gui

local function label(text)
    local item = Instance.new("TextLabel")
    item.Text, item.TextWrapped, item.TextColor3 = text, true, Color3.new(1, 1, 1)
    item.BackgroundTransparency, item.Size, item.Parent = 1, UDim2.new(1, -20, 0, 65), frame
    item.AutomaticSize = Enum.AutomaticSize.Y
    return item
end
local function button(text, callback)
    local item = Instance.new("TextButton")
    item.Text, item.Size, item.Parent = text, UDim2.new(1, -20, 0, 40), frame
    item.Activated:Connect(callback)
    return item
end
local function clear()
    for _, item in ipairs(frame:GetChildren()) do
        if item:IsA("GuiObject") then item:Destroy() end
    end
end
local function call(action, payload)
    local ok, response = pcall(function() return remote:InvokeServer(action, payload) end)
    return ok and response or {error = "Cannot reach application service."}
end
local function menu()
    clear()
    label("Monarch Corporation — Promotion Applications")
    button("View my feedback", function()
        clear()
        local response = call("feedback")
        if response.error then label(response.error) end
        for _, application in ipairs(response.applications or {}) do
            label(application.application .. " — " .. application.state .. "\n" .. application.feedback)
        end
        button("Back", menu)
    end)
    local response = call("catalog")
    if response.error then label(response.error) end
    local found = false
    for name, questions in pairs(response.applications or {}) do
        found = true
        button("Apply for " .. name, function()
            clear()
            label(name)
            local fields = {}
            for _, question in ipairs(questions) do
                label(question)
                local field = Instance.new("TextBox")
                field.PlaceholderText, field.Text = "Your answer (maximum 500 characters)", ""
                field.MultiLine, field.TextWrapped, field.ClearTextOnFocus = true, true, false
                field.Size, field.Parent = UDim2.new(1, -20, 0, 95), frame
                table.insert(fields, field)
            end
            local status = label("")
            local sending = false
            button("Submit application", function()
                if sending then return end
                sending = true
                local answers = {}
                for _, field in ipairs(fields) do table.insert(answers, field.Text) end
                local submitted = call("submit", {application = name, answers = answers})
                status.Text = submitted.error or submitted.message or "Application saved."
                sending = false
            end)
            button("Back", menu)
        end)
    end
    if not found then label("Your current rank has no eligible promotion application.") end
end
toggle.Activated:Connect(function()
    frame.Visible = not frame.Visible
    if frame.Visible then menu() end
end)
