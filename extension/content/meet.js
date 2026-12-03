const meetCaptionRegions = [
  '[role="region"][aria-label*="captions" i], [role="region"][aria-label*="subtitles" i]',
  '[jsname="tgaKEf"], [jsname="DS9Ooe"]',
  '.a4bvKc, div[jscontroller="D1tHje"]',
];
const meetCaptionTurn = '.nMcdL, .nM7Ebe, .T4LgNb, .VbkSUe, [jsname="YSxPC"]';
const meetCaptionSpeech = '.ygicle, .iTTPOb, .bh44bd, .yg30fd, [jsname="bVV8Bd"]';
const meetCaptionName = '.NWpY1d, .zs7PeP, .jxFHg, .NWbcqb, [jsname="r4nke"], [data-sender-name]';
const meetControls = 'button, [role="button"], [role="toolbar"], [role="menu"]';
const meetParticipant = '[data-participant-id]';
const meetParticipantName = '[data-self-name], [jsname="gNMbOd"], .zWfAib';
const meetSelfLabel = /\s*\(you\)\s*$/i;

function meetVisibleText(element) {
  return (element?.innerText ?? element?.textContent ?? '').replace(/\s+/g, ' ').trim();
}

function meetNameText(element) {
  return (element?.getAttribute('data-sender-name') || element?.getAttribute('data-self-name')
    || meetVisibleText(element)).replace(meetSelfLabel, '').trim();
}

function meetRoster(container) {
  const namesById = new Map();
  const names = new Map();
  let selfName = '';
  for (const tile of document.querySelectorAll(meetParticipant)) {
    if (container.contains(tile)) continue;
    const label = tile.matches(meetParticipantName) ? tile : tile.querySelector(meetParticipantName);
    const name = meetNameText(label);
    if (!name) continue;
    const id = tile.getAttribute('data-participant-id');
    namesById.set(id, namesById.has(id) && namesById.get(id) !== name ? '' : name);
    names.set(name.toLocaleLowerCase(), name);
    if (label.hasAttribute('data-self-name') || meetSelfLabel.test(meetVisibleText(label))) selfName = name;
  }
  selfName ||= meetNameText(document.querySelector('[data-self-name]'));
  return { namesById, names, selfName };
}

function meetCaptionOwner(speech, container, roster) {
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
    const names = new Set([meetNameText(row.matches('[data-sender-name]') ? row : null),
      ...labels.map(meetNameText)].filter((name) => name && !/^(speaker|unknown)$/i.test(name)));
    if (names.size > 1) break;
    if (names.size === 1) return { element, speaker: [...names][0] };

    const participantId = row.getAttribute('data-participant-id');
    const linkedName = roster.namesById.get(participantId);
    if (linkedName) return { element, speaker: linkedName };

    // Some caption rows expose the name as a plain sibling or through an accessibility label.
    // Accept these only when they exactly match a participant displayed in Meet.
    const references = (row.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean);
    const candidates = references.map((id) => document.getElementById(id)).filter(Boolean);
    if (row !== speech && branch.previousElementSibling) candidates.push(branch.previousElementSibling);
    const matched = new Set(candidates.filter((node) => !node.contains(speech) && !speech.contains(node))
      .map((node) => roster.names.get(meetNameText(node).toLocaleLowerCase())).filter(Boolean));
    const ariaName = roster.names.get((row.getAttribute('aria-label') || '').trim().toLocaleLowerCase());
    if (ariaName) matched.add(ariaName);
    if (matched.size > 1) break;
    if (matched.size === 1) return { element, speaker: [...matched][0] };
  }
  return { element, speaker: '' };
}

runActionPulseMeeting({
  joined: "button[jsname='CQylAd'], button[data-tooltip*='Leave call' i], button[aria-label*='Leave call' i]",
  ended: '[data-call-ended]',
  captions: meetCaptionRegions,
  captionIdentityAttributes: ['aria-label', 'aria-labelledby', 'data-participant-id'],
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
      const text = meetVisibleText(speech);
      if (!text) continue;
      const { element, speaker } = meetCaptionOwner(speech, container, roster);
      const entry = entries.get(element);
      if (entry) entry.text += ' ' + text;
      else entries.set(element, {
        element,
        speaker: /^(you|me)$/i.test(speaker) && roster.selfName ? roster.selfName : speaker,
        text,
      });
    }
    return [...entries.values()];
  },
  ignore: (text) => /^(live captions (are on|have been turned off)|jump to latest|returning to home screen|you left the meeting|turn on captions|caption settings|format_size)$/i.test(text),
});
