local urlparse = require("socket.url")
local http = require("socket.http")
local https = require("ssl.https")
local cjson = require("cjson")

local item_dir = os.getenv("item_dir")
local warc_file_base = os.getenv("warc_file_base")
local session_cookie = os.getenv("PIXIV_SESSION_COOKIE")
local item_map_raw = os.getenv("item_map") or "{}"
local ok_map, item_map = pcall(cjson.decode, item_map_raw)
if not ok_map or type(item_map) ~= "table" then
  item_map = {}
end

local item_type = nil
local item_value = nil
local item_name = nil

local downloaded = {}
local addedtolist = {}
local abortgrab = false
local killgrab = false
local bad_items = {}
local retry_url = false
local tries = 0
local discovered_outlinks = {}
local url_item = {}
local aborted_items = {}
local url_tries = {}

local function is_internal_host(host)
  if not host or host == "" then
    return true
  end
  host = string.lower(host)
  return host == "www.pixiv.net" or host == "pixiv.net"
      or host == "i.pximg.net" or string.match(host, "%.pximg%.net$") ~= nil
end

local function extract_outlinks(text)
  if not text or text == "" then
    return
  end
  for u in string.gmatch(text, [=[https?://[^%s<>'")%]]+]=]) do
    u = string.gsub(u, [=[[%)%.,;:!%?'" ]+$]=], "")
    local host = string.match(u, "^https?://([^/:]+)")
    if host and not is_internal_host(host) then
      discovered_outlinks[u] = true
    end
  end
end

abort_item = function(item)
  if not item then
    item = item_name
  end
  if item then
    aborted_items[item] = true
    if item == item_name then
      abortgrab = true
    end
    if not bad_items[item] then
      io.stdout:write("Aborting item " .. tostring(item) .. ".\n")
      io.stdout:flush()
      bad_items[item] = true
    end
  end
end

read_file = function(file)
  if file then
    local f = io.open(file, "rb")
    if not f then
      return nil
    end
    local data = f:read("*all")
    f:close()
    return data
  end
  return nil
end

processed = function(url)
  return downloaded[url] or addedtolist[url] or false
end

find_item = function(url)
  local raw = item_map[url]
  if not raw and string.sub(url, 1, 12) == "item-name://" then
    raw = string.sub(url, 13)
  end
  if raw then
    local iid = string.match(raw, "^illust:(%d+)$")
    if iid then
      return {["type"] = "illust", ["value"] = iid, ["raw"] = raw}
    end
  end
  -- See newsmth: redirect attribution must run for every URL in a batch.
  local iid = string.match(url, "^https?://[%w%-%.]*pixiv%.net/ajax/illust/(%d+)")
  if iid then
    return {["type"] = "illust", ["value"] = iid, ["raw"] = "illust:" .. iid}
  end
  return nil
end

set_item = function(url)
  if url_item[url] then
    local owner = url_item[url]
    if owner ~= item_name then
      item_name = owner
      abortgrab = (aborted_items[owner] == true)
    end
    return
  end
  local found = find_item(url)
  if found then
    item_type = found["type"]
    item_value = found["value"]
    url_item[url] = found["raw"]
    if found["raw"] ~= item_name then
      retry_url = false
      tries = 0
      item_name = found["raw"]
      abortgrab = (aborted_items[item_name] == true)
      print("Archiving item " .. item_name)
    end
  end
end

allowed = function(url, parenturl)
  if not url or string.match(url, "^mailto:") or string.match(url, "^javascript:") then
    return false
  end
  local host = string.match(url, "^https?://([^/:]+)")
  if not host then
    return false
  end
  host = string.lower(host)
  return host == "www.pixiv.net" or host == "pixiv.net"
      or host == "i.pximg.net" or string.match(host, "%.pximg%.net$") ~= nil
end

wget.callbacks.download_child_p = function(urlpos, parent, depth, start_url_parsed, iri, verdict, reason)
  return false
end

local function pixiv_headers()
  local h = {["Referer"] = "https://www.pixiv.net/"}
  if session_cookie and session_cookie ~= "" then
    h["Cookie"] = session_cookie
  end
  return h
end

wget.callbacks.get_urls = function(file, url, is_css, iri)
  local urls = {}
  downloaded[url] = true
  local owner = url_item[url] or item_name
  if owner and aborted_items[owner] then
    return urls
  end

  local raw = read_file(file)
  if not raw or #raw == 0 then
    return urls
  end

  local iid = string.match(url, "^https?://[%w%-%.]*pixiv%.net/ajax/illust/(%d+)$")
  if iid then
    local ok, data = pcall(cjson.decode, raw)
    if ok and type(data) == "table" and not data["error"] and type(data["body"]) == "table" then
      extract_outlinks(data["body"]["description"])
      if data["body"]["illustType"] == 2 then
        local m_url = "https://www.pixiv.net/ajax/illust/" .. iid .. "/ugoira_meta"
        if not processed(m_url) then
          addedtolist[m_url] = true
          url_item[m_url] = owner
          table.insert(urls, {url = m_url, headers = pixiv_headers()})
        end
      end
    end
    return urls
  end

  if string.match(url, "^https?://[%w%-%.]*pixiv%.net/ajax/illust/%d+/ugoira_meta$") then
    local ok, data = pcall(cjson.decode, raw)
    if ok and type(data) == "table" and not data["error"] and type(data["body"]) == "table" then
      local z_url = data["body"]["originalSrc"] or data["body"]["src"]
      if type(z_url) == "string" and string.match(z_url, "^https?://") and not processed(z_url) then
        addedtolist[z_url] = true
        url_item[z_url] = owner
        table.insert(urls, {url = z_url, headers = pixiv_headers()})
      end
    end
  end

  return urls
end

wget.callbacks.write_to_warc = function(url, http_stat)
  local status_code = http_stat["statcode"]
  local url_str = url["url"]
  set_item(url_str)
  local owner = url_item[url_str] or item_name
  if not owner then
    abort_item()
    return false
  end
  if aborted_items[owner] then
    return false
  end

  if status_code == 404 or status_code == 410 then
    retry_url = false
    return false
  end
  if status_code == 429 or status_code >= 500 or status_code == 0 then
    retry_url = true
    return false
  end
  if status_code ~= 200 then
    return false
  end

  if string.match(url_str, "^https?://[%w%-%.]*pixiv%.net/ajax/illust/%d+$") then
    local raw = read_file(http_stat["local_file"]) or ""
    local ok, data = pcall(cjson.decode, raw)
    if ok and type(data) == "table" then
      if data["error"] then
        retry_url = false
        return false
      end
      if type(data["body"]) == "table" and data["body"]["illustType"] ~= 2 then
        retry_url = false
        return false
      end
    end
  end

  retry_url = false
  url_tries[url_str] = 0
  return true
end

wget.callbacks.httploop_result = function(url, err, http_stat)
  local status_code = http_stat["statcode"]
  local url_str = url["url"]
  if killgrab then
    return wget.actions.ABORT
  end
  if string.sub(url_str, 1, 12) == "item-name://" then
    set_item(url_str)
    return wget.actions.EXIT
  end
  set_item(url_str)
  local owner = url_item[url_str] or item_name
  if owner and aborted_items[owner] then
    abort_item(owner)
    return wget.actions.EXIT
  end
  if retry_url or status_code == 0 or status_code == 429 or status_code >= 500 then
    retry_url = false
    local t = (url_tries[url_str] or 0) + 1
    url_tries[url_str] = t
    tries = t
    if t > 5 then
      url_tries[url_str] = 0
      tries = 0
      abort_item(owner)
      return wget.actions.EXIT
    end
    local sleep_time = math.max(2, math.random(
      math.floor(math.pow(2, t - 0.5)),
      math.floor(math.pow(2, t))
    ))
    os.execute("sleep " .. sleep_time)
    return wget.actions.CONTINUE
  end
  downloaded[url_str] = true
  url_tries[url_str] = 0
  tries = 0
  return wget.actions.NOTHING
end

wget.callbacks.finish = function(start_time, end_time, wall_time, numurls, total_downloaded_bytes, total_multi_items)
  local bad_items_file = item_dir .. "/" .. warc_file_base .. "_bad-items.txt"
  local f = io.open(bad_items_file, "w")
  if f then
    for k, _ in pairs(bad_items) do
      f:write(k .. "\n")
    end
    f:close()
  end

  local urls_key = os.getenv("PIXIV_UGOIRA_URLS_BACKFEED_KEY")
  if urls_key and urls_key ~= "" then
    local payload = nil
    local count = 0
    for item, _ in pairs(discovered_outlinks) do
      payload = payload and (payload .. "\0" .. item) or item
      count = count + 1
      if count == 1000 then
        https.request("https://legacy-api.arpa.li/backfeed/legacy/" .. urls_key, payload .. "\0")
        payload = nil
        count = 0
      end
    end
    if payload then
      https.request("https://legacy-api.arpa.li/backfeed/legacy/" .. urls_key, payload .. "\0")
    end
  end
end

wget.callbacks.before_exit = function(exit_status, exit_status_string)
  if killgrab then
    return wget.exits.IO_FAIL
  end
  return exit_status
end
