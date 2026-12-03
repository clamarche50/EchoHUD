// Run setup() in the Apps Script editor to authorize CalendarApp and issue a fresh key.
function setup() {
  const calendarId = CalendarApp.getDefaultCalendar().getId();
  const key = Utilities.getUuid() + Utilities.getUuid();
  PropertiesService.getScriptProperties().setProperty("PAIRING_KEY", key);
  console.log("Calendar: " + calendarId + "\nNew pairing key: " + key);
}

function createOnce(calendar, data) {
  const start = new Date(data.start);
  const end = new Date(data.end);
  if (typeof data.title !== "string" || !data.title.trim() || !(end > start)) throw Error();

  // CalendarApp assigns event IDs. Reserve the signed request before writing so
  // overlapping deliveries or a lost response cannot create a second appointment.
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    const store = PropertiesService.getScriptProperties();
    const now = Date.now() / 1000;
    if (Math.abs(now - data.timestamp) > 180) throw Error();
    const records = store.getProperties();
    for (const name of Object.keys(records)) {
      if (name.startsWith("request:") && JSON.parse(records[name]).expires < now) {
        store.deleteProperty(name);
      }
    }
    const name = "request:" + data.id;
    const existing = store.getProperty(name);
    if (existing) {
      const receipt = JSON.parse(existing).receipt;
      if (!receipt) throw Error();
      return receipt;
    }
    const record = {expires: data.timestamp + 181, receipt: null};
    store.setProperty(name, JSON.stringify(record));
    record.receipt = calendar.createEvent(data.title, start, end).getId();
    store.setProperty(name, JSON.stringify(record));
    return record.receipt;
  } finally {
    lock.releaseLock();
  }
}

function doPost(e) {
  let response;
  try {
    const envelope = JSON.parse(e.postData.contents);
    const key = PropertiesService.getScriptProperties().getProperty("PAIRING_KEY");
    if (!key || typeof envelope.body !== "string") throw Error();
    const digest = Utilities.computeHmacSha256Signature(envelope.body, key, Utilities.Charset.UTF_8)
      .map(b => ("0" + ((b + 256) % 256).toString(16)).slice(-2)).join("");
    if (digest !== envelope.mac) throw Error();
    const data = JSON.parse(envelope.body);
    if (!Number.isFinite(data.timestamp) || Math.abs(Date.now()/1000 - data.timestamp) > 180) throw Error();
    const calendar = CalendarApp.getDefaultCalendar();
    let result;
    if (data.action === "connect") {
      result = calendar.getId();
    } else if (data.action === "next_meeting") {
      const now = new Date();
      const horizon = new Date(now);
      horizon.setFullYear(horizon.getFullYear() + 1);
      const params = "singleEvents=true&orderBy=startTime&maxResults=100&timeMin=" +
        encodeURIComponent(now.toISOString()) + "&timeMax=" + encodeURIComponent(horizon.toISOString());
      let event, pageToken;
      do {
        const page = pageToken ? "&pageToken=" + encodeURIComponent(pageToken) : "";
        const response = UrlFetchApp.fetch("https://www.googleapis.com/calendar/v3/calendars/primary/events?" + params + page,
          {headers: {Authorization: "Bearer " + ScriptApp.getOAuthToken()}});
        const feed = JSON.parse(response.getContentText());
        event = (feed.items || []).find(item => item.start && item.start.dateTime &&
          new Date(item.start.dateTime) >= now && item.status !== "cancelled");
        pageToken = feed.nextPageToken;
      } while (!event && pageToken);
      result = JSON.stringify(event ? {title:event.summary || "Meeting", start:event.start.dateTime,
        location:event.hangoutLink || event.location || "", description:event.description || ""} : null);
    } else if (data.action === "list") {
      const now = new Date();
      const horizon = new Date(now);
      horizon.setFullYear(horizon.getFullYear() + 1);
      result = calendar.getEvents(now, horizon, {max: 30}).map(event => {
        const date = event.isAllDayEvent()
          ? Utilities.formatDate(event.getStartTime(), calendar.getTimeZone(), "yyyy-MM-dd")
          : event.getStartTime().toISOString();
        return date + " " + event.getTitle();
      }).join("\n");
    } else if (data.action === "create" && /^[0-9a-f]{32}$/.test(data.id)) {
      result = createOnce(calendar, data);
    } else throw Error();
    response = {ok:true, result:result};
  } catch (error) {
    response = {ok:false};
  }
  return ContentService.createTextOutput(JSON.stringify(response)).setMimeType(ContentService.MimeType.JSON);
}
