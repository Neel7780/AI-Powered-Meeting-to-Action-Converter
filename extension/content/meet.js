const meetCaptionRegions = [
  '[role="region"][aria-label="Captions" i]',
  '[jsname="tgaKEf"], [jsname="DS9Ooe"]',
  '.a4bvKc, div[jscontroller="D1tHje"]',
];
const meetCaptionTurn = '.nMcdL, .nM7Ebe, .T4LgNb, .VbkSUe, [jsname="YSxPC"]';
const meetCaptionSpeech = '.ygicle, .iTTPOb, .bh44bd, .yg30fd, [jsname="bVV8Bd"]';
const meetCaptionName = '.NWpY1d, .zs7PeP, .jxFHg, .NWbcqb, [jsname="r4nke"], [data-sender-name]';
const meetControls = 'button, [role="button"], [role="toolbar"], [role="menu"]';

runActionPulseMeeting({
  joined: "button[jsname='CQylAd'], button[data-tooltip*='Leave call' i], button[aria-label*='Leave call' i]",
  ended: '[data-call-ended]',
  captions: meetCaptionRegions,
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
    const selfName = document.querySelector('[data-self-name]')?.getAttribute('data-self-name')?.trim();
    for (const speech of container.querySelectorAll(meetCaptionSpeech)) {
      if (speech.closest(meetControls) || speech.querySelector(meetCaptionSpeech)) continue;
      // Some Meet layouts nest the speech in a wrapper while keeping the name in a sibling.
      let turn = speech.closest(meetCaptionTurn);
      if (!turn || turn === container || !container.contains(turn)) turn = speech;
      let name;
      if (turn !== speech) {
        name = [...turn.querySelectorAll(meetCaptionName)].find((candidate) =>
          !candidate.contains(speech) && !speech.contains(candidate) && !candidate.closest(meetControls));
      }
      let speaker = (name?.getAttribute('data-sender-name') || name?.textContent || '').trim();
      if (/^(you|me)$/i.test(speaker) && selfName) speaker = selfName;
      const text = (speech.innerText ?? speech.textContent).trim();
      if (!text) continue;
      const entry = entries.get(turn);
      if (entry) entry.text += ' ' + text;
      else entries.set(turn, { element: turn, speaker, text });
    }
    return [...entries.values()];
  },
  ignore: (text) => /^(live captions (are on|have been turned off)|jump to latest|returning to home screen|you left the meeting|turn on captions|caption settings|format_size)$/i.test(text),
});
