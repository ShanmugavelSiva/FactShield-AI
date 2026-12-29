// Every quote is copied from an article that FactShield AI really read. Check the page again before changing a word.
export const challenges = [
  {
    claim: 'The US Federal Reserve cut interest rates in December 2026.', answer: 'REFUTED',
    quote: 'On December 9, the Federal Open Market Committee raised its target range for the federal funds rate from 3.75-4 per cent to 4-4.25 per cent.',
    publisher: 'Open', publication_date: '2026-12-24',
    url: 'https://openthemagazine.com/business/trump-calls-the-us-fed-a-bigger-problem-than-china-why-is-the-man-he-picked-raising-interest-rates',
  },
  {
    claim: 'இந்தியா 2026 டி20 உலகக் கோப்பை இறுதிப் போட்டியில் 96 ரன்கள் வித்தியாசத்தில் வென்றது.', answer: 'SUPPORTED',
    quote: 'ஆமதாபாத்தில் நடந்த இறுதிப் போட்டியில் நியூசிலாந்து அணியை 96 ரன்கள் வித்தியாசத்தில் வீழ்த்தியது சூர்யகுமார் யாதவ் தலைமையிலான இந்திய அணி.',
    publisher: 'BBC News தமிழ்', publication_date: '2026-03-08', url: 'https://www.bbc.com/tamil/articles/cyv9205p6ppo',
  },
  {
    claim: 'The Artemis II mission took astronauts around the Moon.', answer: 'SUPPORTED',
    quote: 'Sending astronauts around the Moon for the first time in more than 50 years and bringing them home safely during the Artemis II mission was just the beginning.',
    publisher: 'NASA', publication_date: '2026-12-22', url: 'https://www.nasa.gov/news-release/nasas-golden-age-historic-2026-from-moon-to-mars/',
  },
  {
    claim: 'சந்திரயான்-3 இரண்டு விண்வெளி வீரர்களுடன் நிலவுக்கு அனுப்பப்பட்டது.', answer: 'REFUTED',
    quote: 'ஆனால் சந்திரயான் -3 திட்டத்தில் இஸ்ரோ, ஆளில்லா விண்கலம் மற்றும் லேண்டரை மட்டும் தான் நிலவுக்கு அனுப்ப உள்ளது.',
    publisher: 'BBC News தமிழ்', publication_date: '2023-07-12', url: 'https://www.bbc.com/tamil/articles/c1vkpr9y6k9o',
  },
  {
    claim: 'Tea shops in Chennai raised the price of a cup of tea from Rs 10 to Rs 12 in April 2022.', answer: 'SUPPORTED',
    quote: 'Tea shops across Chennai city have increased the price of a cup of tea from Rs 10 to Rs 12 and a cup of coffee from Rs 12 to Rs 15 to offset expenses incurred by rising cooking-gas and milk prices.',
    publisher: 'The New Indian Express', publication_date: '2022-04-04',
    url: 'https://www.newindianexpress.com/cities/chennai/2022/Apr/04/tea-coffee-prices-hiked-in-chennaito-rs-12-and-15-respectively-2437590.html',
  },
  {
    claim: 'ரிசர்வ் வங்கி டிசம்பர் 2026 இல் ரெப்போ வட்டி விகிதத்தைக் குறைத்தது.', answer: 'REFUTED',
    quote: 'ரெப்போ வட்டி விகிதத்தை 6% ஆக உயர்த்தியது ரிசர்வ் வங்கி', kind: 'HEADLINE',
    publisher: 'Hindu Tamil Thisai', publication_date: '2026-12-04', url: 'https://www.hindutamil.in/news/business/rbi-raises-repo-rate-by-50-bps-to-6',
  },
  {
    claim: 'சந்திரயான்-3 நிலவின் தென் துருவம் அருகே தரையிறங்கியது.', answer: 'SUPPORTED',
    quote: 'மிகவும் பரபரப்பான அபாயக் கட்டத்தை கடந்து, மாலை 6.04 மணிக்கு நிலவின் தென்துருவத்துக்கு அருகே மான்சினஸ் சி மற்றும் போகுஸ்லாவ்ஸ்கி பள்ளங்களுக்கு இடையே லேண்டர் வெற்றிகரமாக தரையிறங்கியது.',
    publisher: 'Hindu Tamil Thisai', publication_date: '2023-08-24', url: 'https://www.hindutamil.in/news/india/1106335-chandrayaan-3-successfully-landed-on-the-moon.html',
  },
]

/** The same challenge for the whole local day, then the next one. */
export function challengeFor(date) {
  const day = Math.floor(Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()) / 86400000)
  return challenges[day % challenges.length]
}
