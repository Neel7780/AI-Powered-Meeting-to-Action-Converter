const meetCaptionRegions = [
  '[role="region"][aria-label*="captions" i], [role="region"][aria-label*="subtitles" i]',
  '[jsname="tgaKEf"], [jsname="DS9Ooe"]',
  '.a4bvKc, div[jscontroller="D1tHje"]',
];
const meetCaptionTurn = '.nMcdL, .nM7Ebe, .T4LgNb, .VbkSUe, [jsname="YSxPC"]';
const meetCaptionSpeech = '.ygicle, .iTTPOb, .bh44bd, .yg30fd, [jsname="bVV8Bd"]';
const meetSender = '[data-sender-name], [data-speaker-name], [data-participant-name]';
const meetControls = 'button, [role="button"], [role="toolbar"], [role="menu"]';
const meetParticipant = '[data-participant-id], [data-requested-participant-id]';
const meetParticipantName = '[data-self-name], [data-participant-name], [jsname="gNMbOd"], .zWfAib';
const meetCaptionName = `.NWpY1d, .zs7PeP, .jxFHg, .NWbcqb, [jsname="r4nke"], ${meetSender}, ${meetParticipantName}`;
const meetSelfLabel = /\s*\(you\)\s*$/i;

function meetVisibleText(element) {
  return (element?.innerText ?? element?.textContent ?? '').replace(/\s+/g, ' ').trim();
}

function meetNameText(element) {
  return (element?.getAttribute('data-sender-name') || element?.getAttribute('data-speaker-name')
    || element?.getAttribute('data-participant-name') || element?.getAttribute('data-self-name')
    || meetVisibleText(element)).replace(/\s+/g, ' ').replace(meetSelfLabel, '').trim();
}

function meetParticipantIds(element) {
  return ['data-participant-id', 'data-requested-participant-id', 'data-speaker-id', 'data-sender-id']
    .map((attribute) => element.getAttribute(attribute)).filter(Boolean);
}

function meetAccessibleName(label, roster) {
  const value = (label || '').replace(/\s+/g, ' ').trim();
  const explicit = value.match(/^(?:speaker:|caption from)\s*(.+)$/i)
    || value.match(/^(.+?)[’']s profile (?:photo|picture)$/i)
    || value.match(/^profile (?:photo|picture) of (.+)$/i);
  return explicit?.[1].replace(meetSelfLabel, '').trim()
    || roster.names.get(value.replace(meetSelfLabel, '').toLocaleLowerCase());
}

function meetRoster(container) {
  const namesById = new Map();
  const names = new Map();
  let selfName = '';
  for (const tile of document.querySelectorAll(meetParticipant)) {
    if (container.contains(tile)) continue;
    const label = tile.matches(meetParticipantName) ? tile : tile.querySelector(meetParticipantName);
    const name = meetNameText(label);
    if (!name || /^(speaker|unknown(?: speaker)?)$/i.test(name)) continue;
    for (const id of meetParticipantIds(tile)) {
      namesById.set(id, namesById.has(id) && namesById.get(id) !== name ? '' : name);
    }
    names.set(name.toLocaleLowerCase(), name);
    if (label.hasAttribute('data-self-name') || meetSelfLabel.test(meetVisibleText(label))) selfName = name;
  }
  selfName ||= meetNameText(document.querySelector('[data-self-name]'));
  return { namesById, names, selfName };
}

function meetCaptionOwner(speech, container, roster, embeddedLabels) {
  let element = speech.closest(meetCaptionTurn);
  if (!element || element === container || !container.contains(element)) element = speech;

  // A layout can put its speech wrapper inside the actual row, with the name beside the wrapper.
  // Stop before a shared ancestor could lend another turn's name to this caption.
  let branch = speech;
  for (let row = speech; row && row !== container; branch = row, row = row.parentElement) {
    if (row !== speech && row !== element && [...row.querySelectorAll(meetCaptionSpeech)].some((node) =>
      !branch.contains(node) && !node.contains(branch) && !node.closest(meetControls))) break;

    const labels = [...row.querySelectorAll(meetCaptionName)].filter((label) =>
      !label.contains(speech) && !speech.contains(label) && !label.closest(meetControls));
    const names = new Set([meetNameText(row.matches(meetSender) ? row : null),
      ...embeddedLabels.map(meetNameText), ...labels.map(meetNameText)]
      .filter((name) => name && !/^(speaker|unknown(?: speaker)?)$/i.test(name)));
    if (names.size > 1) break;
    if (names.size === 1) return { element, speaker: [...names][0] };

    // Meet can identify the same caption row through a participant reference or its accessible header.
    const references = (row.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean);
    const candidates = references.map((id) => document.getElementById(id)).filter(Boolean);
    if (row !== speech && branch.previousElementSibling) candidates.push(branch.previousElementSibling);
    const avatars = [...row.querySelectorAll('img[alt], [role="img"][aria-label]')]
      .filter((node) => !node.closest(meetControls));
    const matched = new Set([
      ...meetParticipantIds(row).map((id) => roster.namesById.get(id)),
      ...candidates.filter((node) => !node.contains(speech) && !speech.contains(node) && !node.closest(meetControls))
        .map((node) => node.matches(meetCaptionName) ? meetNameText(node)
          : meetAccessibleName(node.getAttribute('aria-label'), roster) || meetAccessibleName(meetVisibleText(node), roster)),
      ...avatars.map((node) => meetAccessibleName(node.getAttribute('alt') || node.getAttribute('aria-label'), roster)),
      meetAccessibleName(row.getAttribute('aria-label'), roster),
    ].filter((name) => name && !/^(speaker|unknown(?: speaker)?)$/i.test(name)));
    if (matched.size > 1) break;
    if (matched.size === 1) return { element, speaker: [...matched][0] };
  }
  return { element, speaker: '' };
}

runActionPulseMeeting({
  joined: "button[jsname='CQylAd'], button[data-tooltip*='Leave call' i], button[aria-label*='Leave call' i]",
  ended: '[data-call-ended]',
  captions: meetCaptionRegions,
  captionIdentityAttributes: [
    'aria-label', 'aria-labelledby', 'alt', 'data-participant-id', 'data-requested-participant-id',
    'data-participant-name', 'data-speaker-id', 'data-sender-id', 'data-speaker-name',
  ],
  trackCaptionTurns: true,
  title: () => {
    const clean = (raw) => {
      const value = (raw || "").replace(/\s*[-–]\s*Google Meet$/i, "").trim();
      return /^meet(?:\s*[-–:|]\s*[a-z]{2,5}-[a-z]{3,5}-[a-z]{2,5})?$/i.test(value) ? "" : value;
    };
    return clean(document.querySelector("[data-meeting-title]")?.getAttribute("data-meeting-title"))
      || clean(document.title);
  },
  read(container) {
    const entries = new Map();
    const roster = meetRoster(container);
    for (const speech of container.querySelectorAll(meetCaptionSpeech)) {
      if (speech.closest(meetControls) || speech.querySelector(meetCaptionSpeech)) continue;
      const embeddedLabels = [...speech.querySelectorAll(meetCaptionName)];
      let text = meetVisibleText(speech);
      if (embeddedLabels.length) {
        const words = speech.cloneNode(true);
        words.querySelectorAll(meetCaptionName).forEach((label) => label.replaceWith(' '));
        text = meetVisibleText(words);
      }
      if (!text) continue;
      const { element, speaker } = meetCaptionOwner(speech, container, roster, embeddedLabels);
      const entry = entries.get(element);
      if (entry && (!speaker || !entry.speaker || entry.speaker === speaker)) {
        entry.text += ' ' + text;
        entry.speaker ||= speaker;
      }
      else entries.set(entry ? speech : element, {
        element: entry ? speech : element,
        speaker,
        text,
      });
    }
    return [...entries.values()].map((entry) => ({
      ...entry, speaker: /^(you|me)$/i.test(entry.speaker) && roster.selfName ? roster.selfName : entry.speaker,
    }));
  },
  ignore: (text) => /^(live captions (are on|have been turned off)|jump to latest|returning to home screen|you left the meeting|turn on captions|caption settings|format_size)$/i.test(text),
});
