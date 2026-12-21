export interface DailyQuote {
  en: string
  zh: string
}

// Original local copy; no external API or attribution is used.
export const QUOTES: readonly DailyQuote[] = [
  { en: "Small steps today, greater possibilities tomorrow.", zh: "今天迈出的一小步，会铺就明天的更多可能。" },
  { en: "Clarity comes from taking the next right step.", zh: "方向，往往在踏实走好下一步时变得清晰。" },
  { en: "Good work grows quietly, one focused day at a time.", zh: "好的成果悄然生长，藏在每一个专注的日子里。" },
  { en: "You do not need every answer to begin.", zh: "不必等所有答案都齐备，再迈出第一步。" },
  { en: "Make room for progress, not just plans.", zh: "给真正的进展留出空间，而不只是计划。" },
  { en: "A calm mind makes better choices.", zh: "心静下来，选择才会更清晰。" },
  { en: "Today's effort is tomorrow's confidence.", zh: "今天的努力，是明天的底气。" },
  { en: "The right pace is the one you can keep.", zh: "适合自己的节奏，才是能长久坚持的节奏。" },
  { en: "Open one door before worrying about the whole hallway.", zh: "先推开一扇门，再去担心整条走廊。" },
  { en: "Preparation turns opportunity into readiness.", zh: "充分的准备，让机会来临时多一份从容。" },
  { en: "Let your curiosity lead the next conversation.", zh: "让好奇心引领下一次对话。" },
  { en: "Progress is still progress, even when it feels slow.", zh: "即使走得慢一些，前进依然是前进。" },
  { en: "A clear next step is enough for today.", zh: "今天，有一个清晰的下一步就已足够。" },
  { en: "Your effort counts, even before the result arrives.", zh: "结果尚未到来，你的努力也早已算数。" },
  { en: "Begin where you are, with what you have.", zh: "就从当下开始，用手边已有的东西出发。" },
  { en: "Every thoughtful application tells a story.", zh: "每一份用心的投递，都在讲述你的故事。" },
  { en: "Confidence grows each time you keep a promise to yourself.", zh: "每次兑现对自己的承诺，信心就会多一点。" },
  { en: "Rest is part of doing your best work.", zh: "好好休息，也是全力以赴的一部分。" },
  { en: "A thoughtful question can open the right door.", zh: "一个好问题，往往能打开对的门。" },
  { en: "Focus on what you can shape today.", zh: "把心力放在今天可以改变的事情上。" },
  { en: "The best route reveals itself while you move.", zh: "最好的路线，常常在行动中慢慢显现。" },
  { en: "Small consistent efforts make a strong foundation.", zh: "持续而微小的努力，会筑成坚实的根基。" },
  { en: "Give your attention to the work that matters.", zh: "把注意力留给真正重要的事。" },
  { en: "You can be prepared without being perfect.", zh: "准备充分，不必追求完美。" },
  { en: "Each conversation is a chance to learn.", zh: "每一次交流，都是一次学习的机会。" },
  { en: "Turn uncertainty into one small experiment.", zh: "把不确定，变成一个微小的尝试。" },
  { en: "Keep going, and let the results catch up.", zh: "继续向前，让结果慢慢追上你。" },
  { en: "Today's focus shapes tomorrow's options.", zh: "今天专注于何处，会影响明天的选择。" },
  { en: "Trust the work you have already done.", zh: "相信你已经付出的那些努力。" },
  { en: "Clarity is built one deliberate hour at a time.", zh: "清晰，是每个认真投入的小时积累出来的。" },
  { en: "A kind word to yourself is also good preparation.", zh: "对自己温和一点，也是一种很好的准备。" },
  { en: "Stay curious, stay grounded, and keep moving.", zh: "保持好奇，脚踏实地，继续向前。" },
]

const DAY_MS = 86_400_000

function hashDay(dayNumber: number): number {
  let hash = Math.imul(dayNumber ^ 0x9e3779b9, 0x85ebca6b)
  hash ^= hash >>> 13
  hash = Math.imul(hash, 0xc2b2ae35)
  hash ^= hash >>> 16
  return hash >>> 0
}

export function getDailyQuoteIndex(date: Date): number {
  const dayNumber = Math.floor(
    Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()) / DAY_MS,
  )
  const length = QUOTES.length
  const half = Math.floor(length / 2)
  // Hash into even/odd slots and alternate parity daily: the choice is stable
  // within a local day, varies pseudo-randomly, and never equals the previous day.
  const slot = hashDay(dayNumber) % half
  const parity = ((dayNumber % 2) + 2) % 2
  return slot * 2 + parity
}

export function getDailyQuote(date: Date): DailyQuote {
  return QUOTES[getDailyQuoteIndex(date)]
}
