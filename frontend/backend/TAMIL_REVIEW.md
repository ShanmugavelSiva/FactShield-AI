# Tamil texts to review

Prepared on 27 December 2026 for a fluent Tamil reader. **No fluent person has read these texts yet.** They were written and
revised by a language model (Claude), so treat every line as a draft.

The website itself is in English. Tamil appears in three places: the suggested questions below, the answers that Gemini writes to
Tamil questions, and quotes. Quotes are copied from the publisher letter by letter and must never be corrected, even if they contain a mistake.

## 1. Suggested questions (`app/rag/followup.py`)

Visitors see these under a Tamil investigation. Please mark each one: natural, understandable but odd, or wrong.

| English | Before | Now | Why it was changed |
|---|---|---|---|
| Why was this claim marked UNVERIFIED? | இந்தக் கூற்று ஏன் UNVERIFIED எனக் குறிக்கப்பட்டது? | not changed | The verdict word stays in English, as in the rest of the page |
| How do the conflicting sources differ, and which is newer? | முரண்படும் ஆதாரங்கள் எப்படி வேறுபடுகின்றன, எது புதியது? | முரண்படும் ஆதாரங்கள் எவ்வாறு வேறுபடுகின்றன? அவற்றில் புதியது எது? | Two questions joined with a comma, as in English |
| Which source contradicts the claim, and what exactly does it say? | எந்த ஆதாரம் கூற்றை மறுக்கிறது, அது சரியாக என்ன சொல்கிறது? | எந்த ஆதாரம் இந்தக் கூற்றுக்கு முரணாக உள்ளது? அதில் என்ன கூறப்பட்டுள்ளது? | மறுக்கிறது can mean "denies". சரியாக can mean "correctly" |
| Show the exact supporting passage. | கூற்றை ஆதரிக்கும் பகுதியை அப்படியே காட்டு. | இந்தக் கூற்றை ஆதரிக்கும் பகுதியை அப்படியே காட்டவும். | காட்டு is an informal command |
| Are these publishers describing the same event? | இந்த வெளியீட்டாளர்கள் ஒரே நிகழ்வைப் பற்றி எழுதுகிறார்களா? | இந்தச் செய்தி நிறுவனங்கள் ஒரே நிகழ்வைப் பற்றியா எழுதுகின்றன? | வெளியீட்டாளர் suggests a book publisher |
| How recent are these reports? | இந்தச் செய்திகள் எவ்வளவு சமீபத்தியவை? | இந்தச் செய்திகள் எப்போது வெளியானவை? | Word for word from English |
| What information is missing? | எந்தத் தகவல் இன்னும் கிடைக்கவில்லை? | not changed | |

## 2. Words that the evidence rules look for

These are not shown. They decide whether a sentence counts as proof, so a missing or wrong one can change a verdict. The tests are in
`tests/test_tamil.py`. Please look for usual newspaper wording that is missing.

| Meaning | Recognized |
|---|---|
| Planned, not happened yet | திட்டமிட்டுள்ளது, நடைபெறவுள்ளது, திறக்கப்பட உள்ளது, வரவுள்ளார், பதவியேற்க இருக்கிறார், எதிர்பார்க்கப்படுகிறது; -ப்படும் at the end of a sentence or before என்று |
| Estimate | -க்கூடும், வாய்ப்புள்ளது, 40 நாட்கள் ஆகும் / பிடிக்கும் |
| Not a plan | திட்டமிட்டபடி தரையிறங்கியது, திறக்கப்பட்டுள்ளது, வந்திருக்கிறார், "பாம்பன் என அழைக்கப்படும் பாலம்" |
| Denial | -வில்லை, இல்லை, மாட்டார், முடியாது, கிடையாது, அல்ல, மறுத்தது, புறம்பானது |
| Numbers | Tamil digits (௪௦), number words up to twenty, the tens, நூறு and ஆயிரம். Compound words such as நாற்பத்தைந்து are not recognized |
| Dates | ஆகஸ்ட் 5, ஆகஸ்டு 5, ஆக.5-ம் தேதி |
| Strong statements in summaries | மட்டும், ஒரே, முதல், ஒருபோதும், அனைத்து, காரணமாக, தலைமையில், பொறுப்பு, உரிமையாளர், அதிகரித்தது, குறைந்தது |

## 3. What still needs a person

1. All seven questions above.
2. Some answers of Gemini to Tamil questions, from a real run. They were not judged for style.
3. Whether readers understand SUPPORTED, REFUTED, MISLEADING and UNVERIFIED in English, or want Tamil words for them.
4. Known limits: -ப்படும் in the middle of a sentence ("திறக்கப்படும் பாலம்") is not read as a plan, because it is often a plain description. A Tamil claim is
   not compared with an English sentence, so such a sentence is shown but settles nothing.

## 4. A real answer to judge

Gemini wrote this on 27 December 2026 to the question சந்திரயான்-3 எந்தத் தேதியில் நிலவின் ஈர்ப்பு விசைப்பகுதிக்குள் நுழைந்தது?

> சந்திரயான்-3 விண்கலம் ஆகஸ்ட் 5-ம் தேதி நிலவின் ஈர்ப்பு விசைப்பகுதிக்குள் நுழைந்தது.

It is the only Tamil answer of that run. Comparisons were summarized in English in that run, also for two Tamil articles.

## 5. Checklist for approval

Please write yes, no or "change to …" for each line. The review is finished only when a person has signed below.

| | Question | Answer |
|---|---|---|
| 1 | Do all seven questions in section 1 sound natural in a news website? | |
| 2 | Are they polite enough for every reader? | |
| 3 | Are கூற்று (claim) and ஆதாரம் (source, evidence) the right words here? | |
| 4 | Is the answer in section 4 correct Tamil, and does it say the same as its source? | |
| 5 | Dates: do ஆகஸ்ட் 5, ஆகஸ்டு 5 and ஆக.5-ம் தேதி mean the same, and is a usual form missing? | |
| 6 | Numbers: are the number words complete enough for headlines? | |
| 7 | Names: is a usual spelling of சந்திரயான்-3 or இஸ்ரோ missing? | |
| 8 | Denials: is a usual newspaper form missing in section 2? | |
| 9 | Plans and estimates: can one of the listed words also describe something that has already happened? | |
| 10 | Are SUPPORTED, REFUTED, MISLEADING and UNVERIFIED understood? If not, which Tamil words? | |
| 11 | In three real Tamil investigations: does each explanation and answer keep the meaning of the quotes, with nothing added or lost? | |
| 12 | In the same three: does the verdict fit the quotes that are shown? | |
| 13 | Are Tamil letters, vowel signs and numbers shown correctly on your phone and computer? | |

## Result of the review

| Reviewer | Date | Texts checked | Changes wanted | Approved: yes or no |
|---|---|---|---|---|
| | | | | |
