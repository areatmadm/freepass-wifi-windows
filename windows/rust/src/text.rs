//! Text helpers: form encoding, URL pieces, and hand-written readers for the five patterns
//! the portal flow needs (no regex engine; see README for the differences from the Swift regexes).

pub type Fields = Vec<(String, String)>;

pub fn assign(fields: &mut Fields, key: &str, value: &str) {
    match fields.iter_mut().find(|f| f.0 == key) {
        Some(field) => field.1 = value.to_string(),
        None => fields.push((key.to_string(), value.to_string())),
    }
}

pub fn lookup<'a>(fields: &'a Fields, key: &str) -> Option<&'a str> {
    fields.iter().find(|f| f.0 == key).map(|f| f.1.as_str())
}

// ---- form encoding -------------------------------------------------------------------------

fn quote_plus(text: &str, out: &mut String) {
    for &byte in text.as_bytes() {
        match byte {
            b'a'..=b'z' | b'A'..=b'Z' | b'0'..=b'9' | b'_' | b'.' | b'-' | b'~' => out.push(byte as char),
            b' ' => out.push('+'),
            _ => {
                const HEX: &[u8; 16] = b"0123456789ABCDEF";
                out.push('%');
                out.push(HEX[(byte >> 4) as usize] as char);
                out.push(HEX[(byte & 15) as usize] as char);
            }
        }
    }
}

pub fn urlencode(fields: &Fields) -> String {
    let mut out = String::new();
    for (i, (key, value)) in fields.iter().enumerate() {
        if i > 0 {
            out.push('&');
        }
        quote_plus(key, &mut out);
        out.push('=');
        quote_plus(value, &mut out);
    }
    out
}

// ---- addresses -----------------------------------------------------------------------------

#[derive(Default)]
pub struct Address {
    pub scheme: String,
    pub host: String,
    pub path: String,
    pub query: String,
}

fn is_delim(c: char) -> bool {
    matches!(c, '/' | '?' | '#')
}

impl Address {
    pub fn new(url: &str) -> Address {
        let mut address = Address::default();
        let mut rest = url;
        if let Some(at) = rest.find("://") {
            if !rest[..at].contains(is_delim) {
                address.scheme = rest[..at].to_lowercase();
                rest = &rest[at + 3..];
                let end = rest.find(is_delim).unwrap_or(rest.len());
                address.host = rest[..end].to_string();
                rest = &rest[end..];
            }
        }
        if let Some(hash) = rest.find('#') {
            rest = &rest[..hash];
        }
        if let Some(mark) = rest.find('?') {
            address.query = rest[mark + 1..].to_string();
            rest = &rest[..mark];
        }
        address.path = rest.to_string();
        address
    }

    pub fn root(&self) -> String {
        format!("{}://{}", self.scheme, self.host)
    }

    pub fn string(&self) -> String {
        let mut out = self.root() + &self.path;
        if !self.query.is_empty() {
            out.push('?');
            out += &self.query;
        }
        out
    }
}

pub fn join(base: &str, reference: &str) -> String {
    if !Address::new(reference).scheme.is_empty() {
        return reference.to_string();
    }
    let origin = Address::new(base);
    if reference.starts_with('/') {
        return origin.root() + reference;
    }
    let directory = match origin.path.rfind('/') {
        Some(i) => &origin.path[..=i],
        None => "/",
    };
    origin.root() + directory + reference
}

/// URL as it goes into the log: query values of `ID`, `ip`, `mac`, `ap_mac` replaced, no
/// fragment, whitespace and control bytes percent-encoded, at most 2000 bytes.
pub fn masked(url: &str) -> String {
    let mut target = Address::new(url);
    let pairs: Vec<String> = target
        .query
        .split('&')
        .filter(|p| !p.is_empty())
        .map(|pair| match pair.split_once('=') {
            Some((key, _)) if matches!(key, "ID" | "ip" | "mac" | "ap_mac") => format!("{key}=<masked>"),
            _ => pair.to_string(),
        })
        .collect();
    target.query = pairs.join("&");
    let mut out = String::new();
    for c in target.string().chars() {
        if c.is_whitespace() || c.is_control() {
            let mut buf = [0u8; 4];
            for b in c.encode_utf8(&mut buf).bytes() {
                out += &format!("%{b:02X}");
            }
        } else {
            out.push(c);
        }
    }
    if out.len() > 2000 {
        let mut cut = 2000;
        while !out.is_char_boundary(cut) {
            cut -= 1;
        }
        out.truncate(cut);
    }
    out
}

// ---- readers -------------------------------------------------------------------------------

fn is_word(c: char) -> bool {
    c.is_alphanumeric() || c == '_'
}

/// ASCII case-insensitive `find` from byte offset `from`.
fn find_ci(hay: &str, needle: &str, from: usize) -> Option<usize> {
    let (h, n) = (hay.as_bytes(), needle.as_bytes());
    if from > h.len() || h.len() - from < n.len() {
        return None;
    }
    (from..=h.len() - n.len()).find(|&i| h[i..i + n.len()].eq_ignore_ascii_case(n))
}

fn rfind_ci(hay: &str, needle: &str) -> Option<usize> {
    let (h, n) = (hay.as_bytes(), needle.as_bytes());
    if h.len() < n.len() {
        return None;
    }
    (0..=h.len() - n.len()).rev().find(|&i| h[i..i + n.len()].eq_ignore_ascii_case(n))
}

fn skip_space(text: &str, mut at: usize) -> usize {
    while let Some(c) = text[at..].chars().next() {
        if !c.is_whitespace() {
            break;
        }
        at += c.len_utf8();
    }
    at
}

/// `["'](http://first\.wifi\.olleh\.com/webauth/redirection\w*\.php[^"']*)["']`, first match.
pub fn branch_link(text: &str) -> Option<&str> {
    const PREFIX: &str = "http://first.wifi.olleh.com/webauth/redirection";
    for (i, quote) in text.char_indices() {
        if !(quote == '"' || quote == '\'') || !text[i + 1..].starts_with(PREFIX) {
            continue;
        }
        let mut at = i + 1 + PREFIX.len();
        while let Some(c) = text[at..].chars().next().filter(|&c| is_word(c)) {
            at += c.len_utf8();
        }
        if !text[at..].starts_with(".php") {
            continue;
        }
        at += 4;
        if let Some(end) = text[at..].find(['"', '\'']) {
            return Some(&text[i + 1..at + end]);
        }
    }
    None
}

/// `document\.cookie\s*=\s*"([^=;"]+)=([^;"]*)"`, every match.
pub fn script_cookies(text: &str) -> Vec<(&str, &str)> {
    const MARK: &str = "document.cookie";
    let mut found = Vec::new();
    let mut from = 0;
    while let Some(i) = text[from..].find(MARK).map(|i| i + from) {
        from = i + 1;
        let at = skip_space(text, i + MARK.len());
        if !text[at..].starts_with('=') {
            continue;
        }
        let at = skip_space(text, at + 1);
        if !text[at..].starts_with('"') {
            continue;
        }
        let name_start = at + 1;
        let name_len = text[name_start..].find(['=', ';', '"']).unwrap_or(0);
        let eq = name_start + name_len;
        if name_len == 0 || !text[eq..].starts_with('=') {
            continue;
        }
        let value_start = eq + 1;
        let Some(value_len) = text[value_start..].find([';', '"']) else { continue };
        let end = value_start + value_len;
        if !text[end..].starts_with('"') {
            continue;
        }
        found.push((&text[name_start..eq], &text[value_start..end]));
        from = end + 1;
    }
    found
}

/// First `>` at or after `from` (or the end of the text).
fn tag_end(text: &str, from: usize) -> usize {
    text[from..].find('>').map_or(text.len(), |e| from + e)
}

/// The `<input[^>]*name="([^"]+)"[^>]*value="([^"]*)"` match whose `<input` ends at `start`,
/// preferring the rightmost `name="` and then the rightmost `value="` like the greedy regex.
/// Returns (name, value, offset just past the value's closing quote).
fn input_pair(body: &str, start: usize) -> Option<(&str, &str, usize)> {
    let mut limit = tag_end(body, start);
    while let Some(n) = rfind_ci(&body[start..limit], "name=\"") {
        let name_start = start + n + 6;
        limit = start + n + 5;
        let Some(name_len) = body[name_start..].find('"').filter(|&l| l > 0) else { continue };
        let after = name_start + name_len + 1;
        let mut vlimit = tag_end(body, after);
        while let Some(v) = rfind_ci(&body[after..vlimit], "value=\"") {
            let value_start = after + v + 7;
            if let Some(value_len) = body[value_start..].find('"') {
                return Some((&body[name_start..name_start + name_len], &body[value_start..value_start + value_len], value_start + value_len + 1));
            }
            vlimit = after + v + 6;
        }
    }
    None
}

/// First `<form ...>...</form>`: its `action` and the `<input>` name/value pairs.
pub fn hidden_form(text: &str) -> Option<(String, Fields)> {
    let mut from = 0;
    let open = loop {
        let i = find_ci(text, "<form", from)?;
        if !text[i + 5..].chars().next().is_some_and(is_word) {
            break i;
        }
        from = i + 1;
    };
    let attrs_end = text[open + 5..].find('>')? + open + 5;
    let close = find_ci(text, "</form>", attrs_end + 1)?;
    let attrs = &text[open + 5..attrs_end];
    let body = &text[attrs_end + 1..close];
    let mut action = None;
    let mut at = 0;
    while let Some(i) = find_ci(attrs, "action=\"", at) {
        if let Some(len) = attrs[i + 8..].find('"') {
            action = Some(attrs[i + 8..i + 8 + len].to_string());
            break;
        }
        at = i + 1;
    }
    let action = action?;
    let mut fields = Fields::new();
    let mut at = 0;
    while let Some(i) = find_ci(body, "<input", at) {
        let start = i + 6;
        match input_pair(body, start) {
            Some((name, value, past)) => {
                assign(&mut fields, name, value);
                at = past;
            }
            None => at = start,
        }
    }
    Some((action, fields))
}

/// The `data: { ... }, url:` block of the consent screen; `None` if absent.
pub fn consent_block(text: &str) -> Option<&str> {
    let mut from = 0;
    while let Some(i) = text[from..].find("data:").map(|i| i + from) {
        from = i + 1;
        let at = skip_space(text, i + 5);
        if !text[at..].starts_with('{') {
            continue;
        }
        let start = at + 1;
        let mut scan = start;
        while let Some(k) = text[scan..].find('}').map(|k| k + scan) {
            let after = skip_space(text, k + 1);
            if text[after..].starts_with(',') && text[skip_space(text, after + 1)..].starts_with("url:") {
                return Some(&text[start..k]);
            }
            scan = k + 1;
        }
    }
    None
}

/// `'(\w+)'\s*:\s*([^,\n]+)`, every match, in order. Values are untrimmed.
pub fn consent_pairs(block: &str) -> Vec<(&str, &str)> {
    let mut found = Vec::new();
    let mut from = 0;
    'scan: while let Some(i) = block[from..].find('\'').map(|i| i + from) {
        from = i + 1;
        let key_start = i + 1;
        let key_len: usize = block[key_start..].chars().take_while(|&c| is_word(c)).map(char::len_utf8).sum();
        let key_end = key_start + key_len;
        if key_len == 0 || !block[key_end..].starts_with('\'') {
            continue;
        }
        let colon = skip_space(block, key_end + 1);
        if !block[colon..].starts_with(':') {
            continue;
        }
        let ws_start = colon + 1;
        let mut value_start = skip_space(block, ws_start);
        let is_value = |c: char| c != ',' && c != '\n';
        if !block[value_start..].chars().next().is_some_and(is_value) {
            // The regex gives one whitespace character back to the value, if it may.
            let Some(last) = block[ws_start..value_start].chars().next_back().filter(|&c| is_value(c)) else {
                continue 'scan;
            };
            value_start -= last.len_utf8();
        }
        let len = block[value_start..].find([',', '\n']).unwrap_or(block.len() - value_start);
        found.push((&block[key_start..key_end], &block[value_start..value_start + len]));
        from = value_start + len;
    }
    found
}

/// `"result_cd"\s*:\s*"(\w+)"`, first match.
pub fn result_code(text: &str) -> Option<&str> {
    const MARK: &str = "\"result_cd\"";
    let mut from = 0;
    while let Some(i) = text[from..].find(MARK).map(|i| i + from) {
        from = i + 1;
        let at = skip_space(text, i + MARK.len());
        if !text[at..].starts_with(':') {
            continue;
        }
        let at = skip_space(text, at + 1);
        if !text[at..].starts_with('"') {
            continue;
        }
        let start = at + 1;
        let len: usize = text[start..].chars().take_while(|&c| is_word(c)).map(char::len_utf8).sum();
        if len > 0 && text[start + len..].starts_with('"') {
            return Some(&text[start..start + len]);
        }
    }
    None
}
