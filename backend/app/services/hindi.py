"""Enough Hindi to search with, without asking a model.

A language model translates a question better (`services/query.py`), but the
free tiers allow about a hundred requests a day and on a bad day none. This
is what is left then: everyday words put into English, and everything else -
names above all - spelled in Roman letters, so "प्रिया" finds "Priya".

The result is a bag of English words in Hindi order. It is for searching
only and is never shown to anybody.

The list is everyday vocabulary, not the bench's. Add a word when somebody
would plausibly say it to a person, not to fix one question.
"""

from __future__ import annotations

import re

# english: every usual spelling, Devanagari and Roman
_WORDS = """
father dad: पापा पिताजी पिता बाबूजी papa pitaji pita babuji
mother mom: मम्मी माँ मां माताजी mummy mumma maa mataji
brother: भाई भैया bhai bhaiya
sister: बहन दीदी behen behan didi
wife: पत्नी बीवी patni biwi
husband: पति pati
son: बेटा बेटे beta bete
daughter: बेटी beti
uncle: चाचा मामा chacha mama
aunt: चाची मौसी बुआ chachi mausi bua
grandfather: दादा नाना दादाजी dada nana dadaji
grandmother: दादी नानी dadi nani
friend: दोस्त यार dost yaar
child children: बच्चा बच्चे bachcha bachche bacche
family: परिवार parivar
people: लोग लोगों log logon
doctor: डॉक्टर doctor daktar
knee: घुटना घुटने ghutna ghutne
teeth dentist: दाँत दांत daant
head: सिर sir
stomach: पेट pet
back: पीठ कमर peeth kamar
eye: आँख आंख aankh
pain: दर्द dard
fever: बुखार bukhar
medicine: दवाई दवा dawai dawa
health: तबीयत सेहत tabiyat sehat
operation surgery: ऑपरेशन सर्जरी operation surgery
hospital: अस्पताल हॉस्पिटल aspatal
money paid cost: पैसा पैसे paisa paise
price cost: कीमत दाम keemat kimat daam
rent: किराया kiraya
salary: तनख्वाह वेतन सैलरी tankhwah vetan
spent expense: खर्च खर्चा kharch kharcha
loan borrowed: उधार कर्ज udhar udhaar karz
bank: बैंक
account: खाता khata
house home: घर मकान ghar makaan makan
room: कमरा kamra
office: ऑफिस दफ्तर daftar
shop: दुकान dukaan dukan
road way: रास्ता सड़क rasta sadak
city: शहर shehar shahar
village: गाँव गांव gaon
school: स्कूल
car: गाड़ी कार gaadi gadi
train: ट्रेन रेल
ticket: टिकट
trip travel: यात्रा सफर घूमने yatra safar ghoomne ghumne
wedding marriage: शादी विवाह shaadi shadi vivah
birthday: जन्मदिन बर्थडे janamdin janmdin
festival: त्योहार tyohar
gift: तोहफा तोहफ़ा गिफ्ट tohfa
food eat: खाना खाने khana khane
water: पानी paani pani
tea: चाय chai
sleep: नींद सोना neend
exercise: कसरत व्यायाम kasrat vyayam
work task: काम kaam
job: नौकरी naukri
meeting: मीटिंग बैठक baithak
company: कंपनी कम्पनी
customer: ग्राहक कस्टमर grahak
hire hiring: भर्ती bharti
launch: लॉन्च शुरू shuru
project: प्रोजेक्ट
money investment investor: निवेश निवेशक इन्वेस्टर nivesh niveshak
contract agreement: करार समझौता अनुबंध karar samjhauta
paper document: कागज कागज़ दस्तावेज़ kagaz dastavez
lawyer: वकील vakil vakeel
book: किताब kitab kitaab
news: खबर ख़बर khabar
phone call: फोन फ़ोन कॉल
message: मैसेज संदेश sandesh
name: नाम naam
number: नंबर
address: पता
problem issue: समस्या दिक्कत परेशानी samasya dikkat pareshani
solution: हल समाधान samadhan
reason why: वजह कारण wajah kaaran karan
advice: सलाह salah
decision decided: फैसला फ़ैसला तय faisla tay
promise promised: वादा वादे vaada vada waada wada
talk said discussed: बात बातें बातचीत baat baatein baatcheet
said told: बोला बोली बोले कहा बताया बताई bola boli bole kaha bataya batayi
asked: पूछा poocha pucha
gave: दिया दी दिए diya
give: देना देने dena dene
took: लिया ली liya
take: लेना लेने lena lene
sent: भेजा भेजी bheja bheji
send: भेजना भेजने भेज bhejna bhejne bhej
bought: खरीदा ख़रीदा kharida khareeda
buy: खरीदना खरीदने kharidna khareedna
sell: बेचना बेचने bechna
meet met: मिलना मिले मिला मिलने milna mile mila milne
remember reminder: याद yaad
forgot: भूल भूला भूली bhool bhula
think: सोचा सोच लगता socha soch lagta
want: चाहिए चाहते चाहता चाहती chahiye chahte chahta chahti
like: पसंद pasand
afraid fear: डर dar
angry: गुस्सा gussa
happy: खुश ख़ुश khush
worried: चिंता चिन्ता chinta
tired: थका थकान thaka thakan
started: शुरुआत shuruaat
finished complete: खत्म ख़त्म पूरा khatam poora pura
pending remaining: बाकी बाक़ी बचा baaki baki bacha
late delayed: देर देरी लेट der deri
quickly: जल्दी jaldi
important: ज़रूरी जरूरी zaroori zaruri jaruri
new: नया नई नए naya nayi naye
old: पुराना पुरानी पुराने purana purani purane
big: बड़ा बड़ी bada badi
small: छोटा छोटी chota chhota choti chhoti
good: अच्छा अच्छी achha accha achhi acchi
bad: बुरा खराब ख़राब bura kharab
expensive: महंगा महँगा mehnga mahanga
cheap: सस्ता sasta
first before: पहले पहला पहली pehle pahle pehla pehli
last previous: पिछला पिछले पिछली pichla pichle pichhle pichhli
next: अगला अगले अगली agla agle agli
after: बाद baad
now: अभी अब abhi ab
morning: सुबह subah
evening: शाम shaam
night: रात raat
day: दिन din
week: हफ्ता हफ्ते हफ़्ते सप्ताह hafta hafte
month: महीना महीने mahina mahine
year: साल वर्ष saal
date: तारीख tareekh tarikh
when date: कब kab
where place: कहाँ कहां kahan kaha
who: कौन किसने किसको kaun kisne kisko
how much many: कितना कितने कितनी kitna kitne kitni
how: कैसे कैसा कैसी kaise kaisa kaisi
why: क्यों kyun kyon
together with: साथ saath
other second: दूसरा दूसरी दूसरे doosra dusra doosri dusri
all: सब सभी sab sabhi
help: मदद madad
idea plan: योजना yojana
goal: लक्ष्य lakshya
money saved savings: बचत bachat
insurance: बीमा इंश्योरेंस beema bima
electricity: बिजली bijli
weather: मौसम mausam
dog: कुत्ता kutta
two: दो
three: तीन teen
four: चार chaar
five: पाँच पांच paanch
ten: दस das
hundred: सौ
thousand: हज़ार हजार hazaar hazar
lakh: लाख
crore: करोड़
battery: बैटरी
video: वीडियो विडियो
photo: फोटो फ़ोटो
app: ऐप एप
user users: यूज़र यूजर यूज़र्स यूजर्स
data: डेटा डाटा
price pricing: प्राइस प्राइसिंग
charge: चार्ज
fees: फीस फ़ीस
budget: बजट
discount: डिस्काउंट
invoice: इनवॉइस
payment: पेमेंट
refund: रिफंड
order: ऑर्डर
delivery: डिलीवरी
deadline: डेडलाइन
client: क्लाइंट
team: टीम
manager: मैनेजर
boss: बॉस
interview: इंटरव्यू
design: डिज़ाइन डिजाइन
designer: डिज़ाइनर डिजाइनर
engineer: इंजीनियर
developer: डेवलपर
founder: फाउंडर फ़ाउंडर
partner: पार्टनर
valuation: वैल्यूएशन
funding: फंडिंग
equity: इक्विटी
share shares: शेयर
marketing: मार्केटिंग
agency: एजेंसी
website: वेबसाइट
email: ईमेल
computer laptop: कंप्यूटर लैपटॉप
mobile: मोबाइल
screen: स्क्रीन
camera: कैमरा
software: सॉफ्टवेयर
hardware: हार्डवेयर
device: डिवाइस
feature: फीचर फ़ीचर
test testing: टेस्ट टेस्टिंग
report: रिपोर्ट
result results: रिज़ल्ट रिजल्ट
signup signups: साइनअप साइनअप्स
subscription: सब्सक्रिप्शन
retention: रिटेंशन
target: टारगेट
gym: जिम
diet: डाइट
appointment: अपॉइंटमेंट
flight: फ्लाइट फ़्लाइट
hotel: होटल
party: पार्टी
movie film: फिल्म फ़िल्म मूवी
college: कॉलेज
exam: एग्जाम परीक्षा
class: क्लास
license: लाइसेंस
passport: पासपोर्ट
visa: वीज़ा वीजा
final: फाइनल फ़ाइनल
update: अपडेट
plan: प्लान
feedback: फीडबैक
offer: ऑफर ऑफ़र
advance upfront: एडवांस
"""

#: Grammar. Dropped, or it would be searched for as if it were a name.
_DROP = frozenset(
    "का की के को से में पर ने और या तो भी ही है हैं था थी थे हो हुआ हुई हुए "
    "क्या कि जो वो वह यह ये इस उस मैं मैंने मुझे मेरा मेरी मेरे हम हमने हमें "
    "हमारा हमारी हमारे आप आपने उन उनका उनकी उनके उसका उसकी उसके उन्होंने उसने "
    "अपना अपनी अपने कर करना करने करता करती करते किया की रहा रही रहे गया गई गए "
    "वाला वाली वाले नहीं ना न कुछ कोई लिए बारे बताओ बताइए था कल परसों आज जब तब "
    "ka ki ke ko se mein me par pe ne aur ya toh to bhi hi hai hain tha thi the "
    "ho hua hui hue kya jo woh wo voh yeh ye is us main maine mujhe mera meri "
    "mere hum humne hume humein hamara hamari hamare aap aapne unka unki unke "
    "uska uski uske unhone usne apna apni apne kar karna karne karta karti "
    "karte kiya raha rahi rahe gaya gayi gaye wala wali wale nahi nahin na "
    "kuch koi liye bare baare batao bataiye kal parso parson aaj jab tab ek एक".split()
)

GLOSS: dict[str, str] = {}
for _line in _WORDS.strip().splitlines():
    _english, _hindi = _line.split(":", 1)
    for _word in _hindi.split():
        GLOSS.setdefault(_word, _english.strip())

_CONSONANTS = dict(
    zip(
        "कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसह",
        "k kh g gh n ch chh j jh n t th d dh n t th d dh n p f b bh m y r l v sh sh s h".split(),
        strict=True,
    )
)
_VOWELS = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ऋ": "ri",
    "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऑ": "o", "ऍ": "e",
}
_SIGNS = {
    "ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "ri", "े": "e",
    "ै": "ai", "ो": "o", "ौ": "au", "ॉ": "o", "ॅ": "e",
}
_NUKTA = {"ज": "z", "फ": "f", "ड": "r", "ढ": "rh", "क": "q", "ख": "kh", "ग": "g"}
_NASAL = {"ं": "n", "ँ": "n"}
_VIRAMA, _NUKTA_SIGN = "्", "़"
_PRECOMPOSED = {"क़": "क़", "ख़": "ख़", "ग़": "ग़", "ज़": "ज़", "ड़": "ड़", "ढ़": "ढ़", "फ़": "फ़"}


def romanise(word: str) -> str:
    """Devanagari as people type it: प्रिया -> priya, अनिल -> anil."""
    for whole, parts in _PRECOMPOSED.items():
        word = word.replace(whole, parts)
    #: (sound, kind): c consonant, v vowel, i the unwritten "a", o other.
    out: list[tuple[str, str]] = []
    i = 0
    while i < len(word):
        ch = word[i]
        if ch in _CONSONANTS:
            sound = _CONSONANTS[ch]
            if word[i + 1 : i + 2] == _NUKTA_SIGN:
                sound = _NUKTA.get(ch, sound)
                i += 1
            out.append((sound, "c"))
            following = word[i + 1 : i + 2]
            if following == _VIRAMA:
                i += 1
            elif following not in _SIGNS:
                out.append(("a", "i"))
        elif ch in _SIGNS:
            out.append((_SIGNS[ch], "v"))
        elif ch in _VOWELS:
            out.append((_VOWELS[ch], "v"))
        elif ch in _NASAL:
            out.append((_NASAL[ch], "c"))
        elif "०" <= ch <= "९":
            out.append((str(ord(ch) - ord("०")), "o"))
        elif ch.isascii():
            out.append((ch, "o"))
        i += 1
    # The unwritten "a" is silent at the end of a word, and between
    # vowel-consonant and consonant-vowel: नमकीन is namkin, not namakin.
    kept: list[str] = []
    for n, (sound, kind) in enumerate(out):
        if kind == "i" and n > 1:
            if n == len(out) - 1:
                continue
            before = out[n - 2][1] in "vi" and kept[-2:-1] != [""]
            after = n + 2 < len(out) and out[n + 2][1] in "v"
            if before and after:
                continue
        kept.append(sound)
    return "".join(kept)


_WORD = re.compile(r"[ऀ-ॿ]+|[A-Za-z0-9']+")


#: "Kal" is yesterday after a past verb and tomorrow otherwise.
_PAST = frozenset(
    "tha thi the kiya kiye hua hui hue gaya gayi gaye bola boli bole bataya "
    "kaha liya diya mila था थी थे किया किए की हुआ हुई हुए गया गई गए बोला बोली बोले "
    "बताया बताई कहा लिया दिया मिला मिले".split()
)
_KAL = frozenset({"kal", "कल"})
_PARSO = frozenset({"parso", "parson", "परसों"})
_AAJ = frozenset({"aaj", "आज"})


_FUTURE = re.compile(
    r"^[a-z]+(?:ega|egi|enge|unga|ungi|oonga|oongi|iye|iyega)$|[\u0900-\u097F](?:ेगा|ेगी|ेंगे|ूंगा|ूंगी|ूँगा|ूँगी|िए|िएगा)$"
)
_SCRIPT = re.compile(r"[\u0900-\u097F]")


def searchable(text: str) -> str:
    """What to match a spoken sentence on: itself, and for Hindi script its
    English words too. The other half of `to_english`: it lets "when is dad's
    surgery" find "पापा की सर्जरी 14 जनवरी को है"."""
    return f"{text} {to_english(text)}" if _SCRIPT.search(text) else text


def to_english(text: str, *, one: bool = False) -> str:
    """English words for a Hindi or Hinglish sentence, in its own order.

    `one` gives a single English word for each, for a filter the user is
    shown; a search wants every synonym.
    """
    out: list[str] = []
    words = {raw.lower() for raw in _WORD.findall(text.replace("।", " "))}
    past = bool(words & _PAST)
    if words & _KAL:
        out.append("yesterday" if past else "tomorrow")
    if words & _PARSO:
        out.append("2 days ago" if past else "day after tomorrow")
    if words & _AAJ:
        out.append("today")
    for raw in _WORD.findall(text.replace("।", " ")):
        word = raw.lower()
        if word in _DROP or _FUTURE.search(word) and word not in GLOSS:
            continue
        if word in GLOSS:
            out.append(GLOSS[word].split()[0] if one else GLOSS[word])
        elif "ऀ" <= word[0] <= "ॿ":
            out.append(romanise(word))
        else:
            out.append(raw)
    return " ".join(out)
