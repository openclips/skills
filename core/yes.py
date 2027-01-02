"""Whether a person's own words say yes to a price.

Words pass by themselves only when the whole message is understood: every part of it is a yes, thanks, a sum, or a choice among
what was shown. One part that nobody here knows is enough to stop, also beside a clear yes, because it can take the yes back. That
is no refusal. The agent, who knows what the person meant, sends the same words again with their meaning in brackets, as in "da, ali
bez muzike (yes, do it)", and the person is not asked twice.

Some things stay a refusal whatever stands in the brackets: a no, a wait, a condition, a wish for the free way and a wish to see
something first. They are read in the same languages: English, Serbian (with Croatian, Bosnian and Montenegrin), Spanish, German,
French, Italian, Portuguese and Russian.

All words stand in the tables below as a person writes them, but in small letters, without accents and in the Latin alphabet. There
`a/b` is one word or the other, `*` any ending, `+` nothing or the endings -te and -mo, and `~` up to three words in between."""
from __future__ import annotations

import re
import unicodedata

REFUSED, DEPENDS, FREE, LOOK, UNKNOWN = "refused", "depends", "free", "look", "unknown"   # why words are no yes

_LETTERS = str.maketrans({**dict(zip("абвгдежзиклмнопрстуфхцчшыэёйјђћљњѓѕќ", (
    "a", "b", "v", "g", "d", "e", "z", "z", "i", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f", "h", "c", "c", "s", "y", "e", "e",
    "j", "j", "dj", "c", "lj", "nj", "dj", "dz", "c"), strict=True)),
    "щ": "s", "ъ": "", "ь": "", "ю": "ju", "я": "ja", "џ": "dz", "đ": "dj", "ß": "ss", "’": "'", "‘": "'", "`": "'",
    "👍": " yes ", "✅": " yes ", "👌": " yes ", "🆗": " yes ", "\ufe0f": "", **dict.fromkeys("🏻🏼🏽🏾🏿", "")})


def _folded(text: str) -> str:
    low = unicodedata.normalize("NFKD", unicodedata.normalize("NFC", text.lower()).translate(_LETTERS))
    return " ".join("".join(c for c in low if not unicodedata.combining(c)).split())


def _table(*rows: str) -> list[str]:
    """The entries of a table as patterns, the longest first."""
    entries = {entry.strip() for row in rows for entry in row.split("|") if entry.strip()}

    def word(one: str) -> str:
        return f"(?:{'|'.join(map(word, one.split('/')))})" if "/" in one else r"\w+(?: \w+){0,2}" if one == "~" else re.escape(one).replace(r"\*", r"\w*").replace(r"\+", "(?:te|mo)?")
    out = [" ".join(map(word, entry.split())).replace(r" \w+(?: \w+){0,2} ", r"(?: \w+){0,3} ") for entry in entries]
    return sorted(out, key=len, reverse=True)


# --- what is understood ----------------------------------------------------------------------------

_IT = r"(?:all of (?:it|them)|all (?:two|three|four|five)|both of them|the rest|it|this|that|them|these|those|both|all|everything)"
_MADE = r"(?:(?:the|this|these|my|our|all|both)(?: (?:the|my|our|whole|full|first|second|third|next|last|finished))* (?:film|video|clip|ad|image|picture|photo|voice|music|wave|batch|order|plan)s?(?: \d+)?)"
_PRICE = r"(?:(?:the |this |that |my |our )?(?:whole |full |total )?(?:estimate|price|sum|amount|payment|cost|charge|total))"
_THAT, _ANY = rf"(?:{_MADE}|{_IT})", rf"(?:{_PRICE}|{_MADE}|{_IT})"
_PAYER = r"(?:me|us|(?:the|my|our|this) (?:card|account|credits))"
# Somebody agrees.
_YES = [r"ye+s+", r"o+k+(?:[ae]+y+)?", r"su+re+", r"da+",
        rf"(?:yes|ok|okay) to {_ANY}",
        r"(?:i|we)(?:'m| am|'re| are)?(?: hereby)? (?:approve|accept|confirm|authori[sz]e|approving|accepting|confirming|authori[sz]ing|agree to|agree with"
        rf"|consent to|will pay|will pay for)(?: {_ANY})?",
        rf"(?:{_PRICE}|it|this|that)(?:'s| is) (?:fine|ok|okay|good|great|perfect|approved|accepted|authori[sz]ed)(?: (?:with|by|for) (?:me|us))?",
        *_table("""yeah | yep | yup | yea | aye | y | k | kk | sure thing | it's a yes | that's a yes | alright | all right | absolutely | definitely
                | certainly | totally | of course | for sure | by all means | with pleasure | agreed | approved | confirmed | accepted | authorized | authorised
                | granted | deal | lgtm | i do | we do | i agree | we agree | i'm in | count me in | i'm sure | i am sure | i'm ready | i am ready | ready
                | i'm/we're fine/ok/okay/happy with it/that/this | price/cost ok/okay/fine/good | price/budget/payment approved | is fine/ok/okay/approved
                | works for me | that/this/it works | fine/ok/okay/good by/with me | looks/sounds good/great/fine/perfect/right | looks/sounds good/great to me
                | good to go | you're/we're/i'm good to go | green light | thumbs up | permission granted | no objections | i don't mind | why not
                | you have/you've got my ok/okay/approval/permission/consent | i give my approval/permission/consent""",
                """jeste | jes | moze | moze tako | moze ova/ta cijena/cena | vazi | naravno | svakako | jasno | tako je | u redu | sve u redu | u redu je | ok je
                | okej | oke | dogovoreno | definitivno | obavezno | slozeno | zelim to | hocu | hocu to | mozemo | mozemo krenuti | slazem se | slazemo se
                | saglasan/saglasna/suglasan/suglasna | saglasan/saglasna/suglasan/suglasna sam | odobravam | odobravamo | odobreno | odobreno je | potvrdjujem
                | potvrdjeno | prihvatam | prihvacam | pristajem | autorizujem | dozvoljavam | zasto/sto ne | zasto/sto da ne | nemam nista protiv
                | odobravam/prihvatam/prihvacam/potvrdjujem/autorizujem cijenu/cenu/placanje/uplatu/trosak/to/iznos | cijena/cena je ok/super/dobra/fer
                | cijena/cena je u redu | dajem odobrenje/dozvolu/saglasnost | dajem ti/vam odobrenje/dozvolu/saglasnost | platicu | siguran/sigurna sam
                | imas/imate odobrenje/dozvolu | imas/imate moje/moju odobrenje/dozvolu/saglasnost/suglasnost | imas/imate zeleno svjetlo/svetlo
                | imas/imate odobrenje/dozvolu da platis/platite/krenes/krenete""",
                """si | si claro | claro | claro que si | por supuesto | vale | de acuerdo | esta bien | correcto | apruebo | lo apruebo | aprobado | acepto
                | acepto el precio/cargo | apruebo el pago/precio | confirmo | confirmado | autorizo | autorizo el pago | autorizado | me parece bien | por que no
                | tienes mi aprobacion/permiso""",
                """ja | jawohl | klar | na klar | ja klar | gerne | ja gerne | naturlich | selbstverstandlich | sicher | einverstanden | ich bin einverstanden
                | in ordnung | das ist in ordnung | passt | genehmigt | bestatigt | freigegeben | freigabe erteilt | warum nicht | alles klar
                | ich autorisiere/genehmige/erlaube die zahlung | du hast meine freigabe/zustimmung/erlaubnis""",
                """oui | ouais | d'accord | je suis d'accord | c'est d'accord | c'est bon | ca marche | ca me va | ca me convient | bien sur | entendu | volontiers
                | absolument | exactement | tout a fait | j'approuve | approuve | j'accepte | j'accepte le prix | je valide | je confirme | j'autorise
                | j'autorise le paiement | pourquoi pas | tu as mon accord | vous avez mon accord""",
                """si va bene | va bene | va benissimo | mi va bene | certo | certamente | d'accordo | sono d'accordo | approvo | approvato | confermo | accetto
                | accetto il prezzo | autorizzo | autorizzo il pagamento | perche no | assolutamente | hai la mia approvazione""",
                """sim | claro que sim | pode | pode ser | aprovo | aprovado | de acordo | concordo | esta bem | ta bom | com certeza | beleza | combinado
                | autorizo o pagamento | por que nao | voce tem minha aprovacao/permissao""",
                """horoso | soglasen | soglasna | konecno | odobrjaju | podtverzdaju | utverzdaju | razresaju | ja razresaju oplatu | podtverzdaju oplatu | ladno
                | mozno | mne podhodit"""),
        # A bare yes elsewhere.
        *(re.escape(_folded(word)) for word in ("tak", "ano", "igen", "evet", "tamam", "olur", "ναι", "так", "добре", "jo", "joo", "kyllä", "jah", "hai", "akkoord", "はい", "お願いします", "いいよ", "好", "好的", "可以", "是", "是的", "行", "同意",
                                                "네", "예", "좋아요", "نعم", "אוקיי", "כן", "हाँ", "हां", "ठीक है", "ya", "baik", "vâng", "có", "ใช่", "oo", "sige", "ie", "haan"))]
# Somebody says to begin, to go on or to pay.
_ORDER = [rf"(?:do|make|try|start|run|render|generate|create|produce|build|launch|finish|start with|go with) {_THAT}",
          rf"(?:pay|pay for|bill|charge|spend|approve|accept|authori[sz]e) (?:{_PAYER}|{_ANY})", rf"use {_PAYER}",
          r"(?:buy|purchase|confirm) (?:it|this|that|them|all of them|the payment)", rf"(?:proceed|continue|carry on|go ahead) with {_ANY}",
          rf"you (?:can|may) (?:start|begin|go ahead|proceed|continue|spend|pay|do|make|run|charge|bill)(?: (?:{_PAYER}|{_ANY}))?",
          *_table("""approve | confirm | feel free | go | go ahead | go-ahead | go right ahead | go for it | go on | carry on | keep going | proceed | continue
                  | start | begin | launch | render | generate | pay | buy | please do | do so | let's go | lets go | let's go ahead
                  | let's do/make/run/start/take/try it/this/them | do as you suggest | do what you suggest/recommend | go with your recommendation
                  | get started | get going | get it done | make it so | make it happen | just do it | ship it | take my/the money""",
                  """ajde | hajde | ajmo | hajdemo | idemo | idemo dalje | krecemo | da krenemo | da pocnemo | da uradimo to | neka bude | neka ide | gas
                  | kreni+ | kreni+/idemo s/sa prvim | nastavi+ | pokreni+ | pokreni+ to/sve | uradi+ | uradi+ to/sve/ga/ih/ovo/tako | radi | radite | radi to
                  | napravi+ | napravi+ to/sve/ga/ih/ovo/film/video/klip/reklamu/sliku/slike | sredi+ | sredi+ to/sve | pocni+ | zapocni+ | zavrsi+ | zavrsi+ to
                  | plati+ | plati+ to | naplati+ | naplati+ mi/to | skini+ kredite | skini+ s/sa kartice | trosi | trosi/potrosi kredite
                  | trosi/potrosi te/moje kredite | izvrsi+ | izvrsi+ to/sve/plan | samo naprijed | samo napred | mozes | mozete
                  | mozes/mozete krenuti/poceti/nastaviti/platiti/naplatiti | mozes/mozete odmah/slobodno krenuti/poceti/nastaviti/platiti/naplatiti
                  | mozes/mozete skinuti/uzeti pare/novac/kredite | mozes/mozete skinuti/uzeti pare/novac s/sa kartice""",
                  """adelante | listo | venga | dale | hazlo | hazla | hazlos | hagalo | hazlo todo | procede | empieza | puedes empezar/hacerlo/cobrar/pagar
                  | cobralo | pagalo | vamos""",
                  """mach das | mach es | mach weiter | machen wir | leg los | legen sie los | los | los geht's | fang an | fangen sie an | starte | starten
                  | du kannst anfangen/loslegen/starten/abbuchen | bezahl das | bezahl es | buch es ab""",
                  """vas-y | allez-y | allons-y | on y va | c'est parti | lance | lancez | lance-le | fais-le | faites-le | commence | commencez
                  | tu peux commencer/payer | vous pouvez commencer/payer""",
                  """procedi | procedete | fallo | fallo pure | vai | vai pure | avanti | facciamolo | andiamo | puoi iniziare/procedere/addebitare | paga pure""",
                  """pode fazer/seguir/ir/comecar/cobrar/pagar | faz | faca | faca isso | vai em frente | bora | comece""",
                  """davaj | davajte | delaj | delajte | zapuskaj | zapuskajte | nacinaj | nacinajte | poehali | oplacivaj | oplacivajte | mozes nacinat""")]
# Praise is a yes as an answer. Behind an order ("make it perfect") it asks for something.
_PRAISE = _table("""fine | good | very good | great | perfect | excellent | awesome | amazing | wonderful | cool | nice | super | lovely | exactly | correct
                   | right""",
                 "odlicno | dobro | vrlo dobro | savrseno | muy bien | bien | perfecto | genial | bueno | gut | sehr gut | perfekt | prima",
                 "parfait | tres bien | benissimo | perfetto | ottimo | perfeito | otimo | otlicno")
# Thanks, politeness and "now". They say nothing about the yes.
_BESIDE = _table("""please | pls | thanks | thank you | thank you very much | thanks a lot | many thanks | cheers | now | right now | right away | immediately
                   | today | asap | already | then | and | so | just | oh | ah | well | hmm | hm | hey | hi | sir | ma'am | for me | for us | from me
                   | from us | no problem | no problem at all | no worries | no rush | not a problem | at this/that price | as agreed/discussed/planned/shown
                   | nice price | i said | i like it | i love it | love it | it is not expensive | nothing against it | i can't wait | can't wait | don't wait""",
                 """molim | molim te | molim vas | hvala | hvala ti | hvala vam | hvala puno | sad | sada | odmah | danas | samo | slobodno | onda | pa | i
                   | e | evo | brate | nema problema | nema frke | bez problema | ne brini | nemoj cekati | nije skupo | po toj cijeni/ceni | od mene
                   | s moje strane""",
                 """por favor | gracias | muchas gracias | ya | ahora | y | no hay problema | sin problema | bitte | bitte schon | danke | jetzt | sofort
                   | heute | und | kein problem | s'il te plait | s'il vous plait | merci | maintenant | tout de suite | et | pas de probleme | pas de souci""",
                 """per favore | grazie | subito | ora | adesso | pure | nessun problema | por favor | obrigado | obrigada | agora | sem problema
                   | sem problemas | pozalujsta | spasibo | sejcas""")
# An answer that chooses among what was shown.
_CHOICE = [r"(?:(?:i(?:'ll| will)? take|i choose|i want|take|use|go with|start with|uzmi|uzmite|idemo sa) )?(?:the )?"
           r"(?:first|second|third|fourth|last|other|paid|full|whole) (?:one|ones|option|version|wave|plan|film|video)",
           "the (?:first|second|third|fourth|last|other)",
           r"(?:option|number|wave|version|talas|opcija|opciju|broj) (?:\w|\d+)", _IT,
           *_table("""prva | prvu | prvi | prvim | prvi talas | druga | drugu | drugi | tu/onu placenu | oba | obe | obje | sva tri | sve
                   | cijeli/celi/ceo plan/film | el/la primero/primera/segundo/segunda | los/las dos | todo | todos | die erste/zweite | beide | alles
                   | alle drei | la premiere/deuxieme | les deux/trois | tout | la prima/seconda | tutti e due/tre | tutto | a primeira/segunda
                   | os dois/tres | tudo""")]
# Words that sound like a yes and may mean another thing: a part of the estimate, or that nothing more is needed.
_UNCLEAR = ["all good", "yeah right", "(?:make|get|do) (?:it|this|that) (?:under|below|within|for (?:under|below|less))",
            "(?:all|everything) is (?:good|fine|ok|okay)", rf"(?:only|just|samo|solo|nur|seulement|so|tolko) (?:{'|'.join(_CHOICE)})"]

# --- a sum -----------------------------------------------------------------------------------------

_WORDS = {word: n for n, words in {
    1: "one jedan jednu un uno una ein einen eine une um uma odin",
    2: "two dva dvije dve dos zwei deux due dois duas",
    3: "three tri tres drei trois tre",
    4: "four cetiri cuatro vier quatre quattro quatro cetyre",
    5: "five pet cinco funf cinq cinque pjat",
    6: "six sest seis sechs sei",
    7: "seven sedam siete sieben sept sette sete sem",
    8: "eight osam ocho acht huit otto oito vosem",
    9: "nine devet nueve neun neuf nove devjat",
    10: "ten deset diez zehn dix dieci dez desjat",
    15: "fifteen petnaest quince",
    20: "twenty dvadeset veinte zwanzig vingt venti vinte dvadcat", 30: "thirty trideset treinta",
    50: "fifty pedeset cincuenta cinquante cinquanta cinquenta",
    100: "hundred sto stotinu cien hundert cent cento cem"}.items() for word in words.split()}
_NUMBER = rf"(?:\d+(?:[.,]\d+)*k?|\b(?:{'|'.join(_WORDS)})\b)"
_CREDITS = r"(?:credit[oi]?s?|crediti|kredit\w*|tokens?)"
_MONEY = r"(?:usd|eur|dollar\w*|dolar\w*|bucks?|euros?|evr\w*|pounds?)"
_SUM = re.compile(rf"(?P<of>\b(?:the|a|our|my|this|that|his|her) )?(?:(?P<sign>[$€£⚡]) ?(?P<n1>{_NUMBER})|(?P<n2>{_NUMBER}) ?(?:more )?(?P<unit>[$€£⚡]|{_CREDITS}\b|{_MONEY}\b|cents?\b))"
                  r"(?P<next> (?!(?:estimate|price|one|version|option|plan|budget|sum|limit|and|is|are|or|please|now|it|for|to|at|on|in|ok|okay|fine|each|per|total|max|if|but|then|with|from|this|that|the|a|you|we"
                  r"|i|go|yes|de|po|za|je|more|worth|credits?)\b)[a-z]\w+)?")
_LIMIT = (r"(?:up to|at most|max\w*|no more than|(?:not?|don't|do not) (?:\w+ )?(?:more than|over|above|beyond)|under|below|less than|within|limit\w*|only"
          r"|do|najvise|ne(?:moj)? (?:\w+ )?(?:vise od|preko)|ispod|hasta|no (?:\w+ )?mas de|bis(?: zu)?"
          r"|hochstens|nicht (?:\w+ )?mehr als|jusqu'a|pas (?:\w+ )?plus de|fino a|massimo|non (?:\w+ )?piu di|ate|nao (?:\w+ )?mais (?:de|que)|ne bolse)")
_AT_MOST = re.compile(rf"\b{_LIMIT}(?: \w+){{0,2}} $")
_UNDER = re.compile(r"\b(?:under|below|less than|ispod|manje od|unter|weniger als|menos de|por debajo de|moins de|en dessous de|sotto|meno di|abaixo de)(?: \w+){0,2} $")   # five itself is no longer under five
_NOTHING_MORE = (r"(?:(?:and )?(?:max\w*|at most|tops|or less|no more|not more|nothing more|not a cent more"
                 r"|i ne vise|i ni centa vise|nada mas|nicht mehr|rien de plus|niente di piu|nada mais))")
_EACH = re.compile(r"\b(?:each|per|apiece|every|svak\w+|po komadu|cada|jede\w*|pro|chacun\w*|ciascun\w*|kazd\w+)\b")
_A_SUM = rf"(?:(?:for|at|within|za|po|por|fur|pour|per|to|max|{_LIMIT}) )*" \
         rf"(?:[$€£⚡] ?{_NUMBER}|{_NUMBER} ?(?:[$€£⚡]|{_CREDITS}\b|{_MONEY}\b|cents?\b))" \
         rf"(?: (?:each|for each|per clip|in total|total|{_NOTHING_MORE}))*"

# --- what stays a refusal ----------------------------------------------------------------------------

_AGAIN = _table("""no problem* | no worries | no rush | not a problem | no objection* | can't wait | don't/not wait | don't worry | don't ask
                  | don't/not cancel | don't mind | don't/not start over/from | not bad | not expensive | isn't expensive | not too much | never mind the
                  | not the free one/version/option | not/don't/never ~ twice/double/extra | first thing | if possible | if you can | tell me if/when
                  | let me know if/when | if something/anything""",
                """nema problema | nemoj cekati | ne brini | nije skupo | nije besplatn* | ne moras/morate/treba ~ pitati/cekati/pitas | znam koliko
                  | kad mogu da vidim | ako moze | ako mozes | ako je moguce | javi ako/kad | javi mi ako/kad | no hay problema | no te preocupes | no es caro
                  | si es posible | kein problem | nicht teuer | wenn moglich | pas de probleme/souci | pas cher | si possible | nessun problema | non e caro
                  | se possibile | sem problema* | se possivel""")   # idioms with a no or an if in them
# A part of the message that says no, or not now, by itself.
_NO = _table("""no | nope | nah | never | no way | no thanks | no thank you | don't | do not | stop | stop it/this/here/everything/now/please
               | stop right there | stop the job | you can stop | wait | wait a moment/minute/second/bit | wait until tomorrow | hold | hold on | hold it
               | hang on | pause | later | tomorrow | not today | not now | not yet | maybe | maybe later/tomorrow | perhaps | no need | not necessary
               | leave/skip/drop it/this/that | cancel | nevermind | not so fast | one moment | just a second/moment | question | why | what | how much
               | not ok/okay/good/fine/interested | denied | rejected | negative | decline | skip | it's a no
               | not a yes | yes or no | da ili ne | si o no | ja oder nein | oui ou non | sim ou nao | nothing | no budget | let's not | let's wait/stop
               | let's stop here | i'm good | we're good | lol | haha | i don't want it/this/that/to | i would/i'd rather not/wait | i'd prefer not to
               | the price is not ok/okay/good | it's/this/that is not ok/okay | until/after tomorrow""",
             """ne | ne hvala | nemoj | nemoj to | nikako | stani | stani malo | stoj | cekaj | cekaj malo | sacekaj* | kasnije | sutra | tek sutra | mozda
               | mozda sutra/kasnije | ne treba* | ne treba mi | ne treba mi to | ne zelim | ne moze | ne bih | nista | dosta | dosta je | zaboravi | batali
               | mani se | pusti | pusti sad | ne sad | ne sada | ne jos | jos ne | necu | necu to | drugi put | koliko | zasto | sta | preskupo | skupo
               | nemoj/nemojte da uradis/uradite | nemam para/budzet | nema para | ne zanima me | bolje ne | bolje da ne | da vidim | da vidimo
               | nije mi potrebno""",
             """no gracias | espera* | espera un momento | manana | mas tarde | luego | quizas | tal vez | tal vez manana | no quiero | no lo hagas | mejor no
               | claro que no | que no | para nada | olvidalo | dejalo | nein | nein danke | warte* | warte kurz | spater | morgen | vielleicht
               | vielleicht spater | stopp | lieber/bitte/eher/gar nicht | mach das/es nicht | ich will nicht | lass es | lass mal | vergiss es | non
               | non merci | attends | attendez | attends un peu | plus tard | demain | peut-etre | je n'approuve pas | ne le fais/faites pas | ne fais rien
               | laisse tomber | no grazie | aspetta* | dopo | piu tardi | domani | forse | non farlo | non fare niente | lascia stare | nao
               | nao obrigado/obrigada | mais tarde | amanha | talvez | nao faca | nao faz nada | deixa pra la | net | net spasibo | ne nado | podozdi*
               | pozze | zavtra | mozet byt | zabud | nicego ne delaj""",
             "hayir | belki | bekle | nem | nie | nie teraz | geen | nee | οχι | لا | " + " | ".join(map(_folded, ("hayır", "いいえ", "不", "不要", "아니요"))))
_NEGATED = r"(?:not|never|no|nothing|none|nobody|without|zero|dont|cant|cannot|wont|(?:do|does|did|has|have|is|are|was|ca|wo|should|would)n't" \
           r"|ne|ni|nije|nisam|nisi|nismo|nisu|nemoj\w*|necu|necemo|nikad\w*|nista|niko|nitko|bez|nemam|nemas" \
           r"|sin|nada|nunca|ningun\w*|nicht|nichts|kein\w*|ohne|nie|niemals|pas|rien|sans|jamais|aucun\w*|non|niente|nulla|senza|mai|nessun\w*|nao|sem|nenhum\w*|net|nicego)"
# To pay, to spend, to begin and to agree. A "no" up to three words before one of these takes the yes back, wherever it stands.
_WHAT = "|".join(_table("""charge* | charging | bill | billing | pay | paying | payment* | spend | spending | debit* | deduct* | purchase* | money | balance
                          | wallet | my card | this card | credits | cent | cents | start | starting | begin | launch* | proceed | go ahead | do it | do this
                          | run it | make it | approve* | approval | authorize* | authorise* | agree* | consent | permission | sure | ready | convinced
                          | say yes | said | dollar | euro""",
                """naplat* | naplac* | platiti | platis | plati | platim | platite | placa* | tros* | potros* | skid* | skines | skinuti | pare | novac
                  | novca | dinar* | centa | kredite | kredita | karticu | karticom | kreni | krec* | pokre* | pocn* | poceti | zapoc* | odobr* | slazem
                  | pristajem | prihvat* | sigur* | sprem* | rekao | rekla | potvrdi* | dozvol* | saglas* | moj racun | mog racuna""",
                """cobr* | pagar | pague* | pagues | pago | gast* | dinero | tarjeta | empiece* | empec* | lanc* | inici* | apruebo | acepto | seguro | segura
                  | de acuerdo | factur* | compr* | aprobacion | permiso | dije | dicho | euro | centimo | abbuch* | belast* | bezahl* | zahl* | geld | kosten
                  | karte | start* | anfang* | beginn* | genehmig* | einverstanden | sicher | kauf* | freigabe | erlaubnis | gesagt | cent | debit* | achet*
                  | accord | dit | centime | paie* | payer | depens* | argent | lance* | commenc* | d'accord | sur | sure | addebit* | pagare | pagamento
                  | spend* | soldi | inizi* | approvo | sicuro | compr* | approvazione | detto | aprovacao | permissao | disse | dinheiro | comec* | aprovo
                  | concordo | certeza | spisyv* | plati* | oplat* | trat* | deneg | dengi | zapusk* | nacin* | soglas* | razresaju | govoril* | skazal*"""))
_TAKES_BACK = [
    rf"{_NEGATED}(?: \w+){{0,3}} (?:{_WHAT})", rf"(?:{_WHAT})(?: \w+){{0,2}} (?:nothing|nobody|nicht|nichts|rien|pas|nada|niente|nulla|nista|nicego|ne$|no$|not$)",
    *_table(
    """hold/pause/postpone/delay/shelve/park/stop/cancel ~ render/payment/film/video/this/it/that/off/for | on hold | hold off | cancel* | abort | call it off
      | forget it | never mind | sleep on it | can't decide | run/send it past/to my boss/manager/client | denied | do anything
      | too expensive/pricey/much/high | cheaper ~ please | make it cheaper | something cheaper | can it be cheaper | a cheaper one | lower the price
      | not at this/that price | not for ~ price | i will/must/have/need/want ~ think/check/decide/ask | i'll ~ think/check/decide/ask
      | let me think/check/decide/ask | think about it | get back to you | i'm thinking | my mind | take back | withdraw ~ approval | revoke* | refund*
      | money back | i refuse | i decline | i disagree | disapprove | unsure | not ~ now/yet/today | how much ~ cost | how much is
      | waiting ~ approval/permission/answer/ok | still waiting/deciding/thinking | pending | needs approval | you need ~ approval/permission | hands off
      | leave/keep my wallet/credits/money/card | keep ~ out | on ice | stop before | except the paid ~ part/step | by nobody | a no | say no | not at ~ price
      | changed ~ mind | another film | i/we need ~ approval/permission/sign-off/ok | need ~ sign off | need* to be approved | approval first | ask ~ first
      | only ~ outline/script/idea/draft/plan | outline/script/idea/concept/storyboard only | i might/may/could/would/will ~ say/approve/agree | maybe i'll/i
      | should be approved | don't like the price | over/out budget | not in the budget | over/out of budget | not worth | half the price | for less
      | a discount | make a cheaper | boss's/manager's/client's ~ approval/permission/ok/sign-off | i never/didn't | you said""",
    """ne/nemoj ~ sad/sada/jos/danas | bez para | koliko kosta | koliko je | preskupo | skupo je | previse je | jeftinije ~ molim | napravi jeftinije
      | moze jeftinije | smanji* cijenu/cenu | pojeftini | odlozi* | odustan* | odustaj* | otkaz* | storniraj | zaustavi* | pauziraj | razmislicu | razmislim
      | razmislimo | razmisliti | moram/treba ~ pitati/provjeriti/razmisliti/vidjeti | da pitam | da razmislim* | da sacekamo | da ~ dogovorimo
      | nemas/nemate ~ odobrenje/dozvolu | predomisli* | cekam* ~ odobrenje/potvrdu/odgovor/platu | povlacim | vrati* ~ pare/novac | sve osim | nista ne kosta
      | trebas ~ odobrenje/dozvolu | stani prije | ne dolazi u obzir | nema sanse | ni slucajno | samo me zanima | nije mi jasno | ne razumijem | ne razumem
      | ipak ne | ipak nemoj | radije ne""",
    """ahora no | todavia no | aun no | no todavia | noch nicht | jetzt nicht | nicht ~ jetzt/heute | fang* ~ nicht an | pas ~ maintenant/encore/aujourd'hui
      | non ~ ora/ancora/adesso/oggi | ainda nao | agora nao | nao ~ agora/ainda | ne ~ sejcas/segodnja | cuanto cuesta | was kostet | combien
      | quanto costa/custa | skolko stoit | demasiado caro | muy caro | mas barato | baja el precio | cancela* | dejame pensar* | lo pensare | voy a pensar*
      | cambie de idea | devuelve* | espero ~ aprobacion/respuesta | retiro ~ aprobacion | zu teuer | billiger | abbrechen | auf keinen fall | ich uberlege*
      | lass mich uberlegen | denke daruber nach | anders uberlegt | warte ~ auf | gib nichts aus | trop cher | moins cher | baisse* le prix | annule*
      | pas question | attends ~ accord/reponse | reflechir | change d'avis | surtout pas | troppo caro | meno caro | annulla | aspetto ~ approvazione
      | ci penso | fammi pensare | cambiato idea | muito caro | mais barato | vou pensar | deixa eu pensar | mudei de ideia | espero ~ aprovacao | dorogo
      | desevle | zdu ~ odobrenija/otveta | podumaju | peredumal*""")]
_IF = _table("""if | unless | as long as | provided | providing | assuming | depending | only when | on condition
               | after/once/when/until/till i/we/he/she/they/my/our | as soon as i/we/he/she/they/my/our | after/until my/lunch/monday/friday/tomorrow
               | before you start | after/once/when/until ~ confirm*/approve*/check*/agree*/reply/replies/back/works
               | when/once it is/it's ~ under/below/cheaper/free/less | only if/when""",
             """ako | tek poslije/posle/nakon/kad/kada/kad | ukoliko | pod uslovom | pod uvjetom | osim ako | dok god
               | kad/kada/cim/tek/posto ~ potvrdi*/odobri*/vidim*/provjeri*/proveri*/kazem*/javi*/dobijem*/vrati*/dogovorim*""",
             """si es | si cuesta | si no | siempre que | con tal | cuando ~ confirme/apruebe/diga/vea/vuelva | wenn | falls | sofern | sobald | si c'est
               | si ca | s'il coute | quand je | des que | a condition | se e | se costa | se non | quando confermo/approvo | se for | se custar | quando eu
               | esli | kogda ja""")
_FREE = _table("""free only | only free | just free | for free | free of charge | is free | it's free | if free | the free
                 | free version/option/one/way/plan/tier/part/tool/tools/preview/model | no cost | zero cost | at no cost | make it free | prefer free
                 | besplatn* | gratis | gratuit* | kostenlos* | umsonst | de graca""") + [r"[$€£⚡]0(?:[.,]0+)?(?![.,\d])", r"(?<![\d.,])0 (?:dollars?|credits?|euros?|dolara|kredita)"]
_LOOK = _table("""show me ~ first | first show | but first | let me see | see it first | see ~ first | preview only | only ~ preview | just ~ preview
                 | preview first | want to see | make/make me a preview | send/give/show me the/a preview/script/plan | send it to me first""",
               """pokazi* ~ prvo | mogu prvo vidjeti/videti | ~ prvo vidi | napravi/napravi mi pregled | prvo ~ pokazi* | ali prvo | samo pregled
                 | prvo pregled | posalji/daj mi pregled | najprije ~ pokazi* | muestra* ~ primero | ensename primero | ver* ~ primero | primero muestra*
                 | pero primero | solo la vista previa | zeig ~ zuerst | zeig ~ erst | zuerst zeig* | erst/vorher sehen | aber erst | nur die vorschau
                 | montre* ~ d'abord | montre-moi ~ d'abord | voir d'abord | mais d'abord | juste l'apercu | fammi vedere | vederlo prima | prima fammi
                 | ma prima | solo l'anteprima | mostr* ~ primeiro | mostre-me primeiro | ver primeiro | primeiro ~ mostra* | mas primeiro | so a previa
                 | snacala pokazi | pokazi snacala | snacala posmotret/uvidet | no snacala""")

_WHOLE = r"(?<![\w'])(?:{})(?![\w'])"
_PARTS = {kind: [re.compile(rf"(?:{one})(?= |$)") for one in patterns] for kind, patterns in {
    REFUSED: _NO, FREE: ["free", "only free"], LOOK: _table("show me | pokazi | pokazi mi | muestrame | zeig mir | montre-moi | mostre-me"),
    "unclear": _UNCLEAR, "yes": _YES, "order": _ORDER, "praise": _PRAISE, "choice": _CHOICE, "sum": [_A_SUM], "beside": _BESIDE}.items()}
_STAYS = {why: re.compile(_WHOLE.format("|".join(patterns))) for why, patterns in {FREE: _FREE, LOOK: _LOOK, REFUSED: _TAKES_BACK, DEPENDS: _IF}.items()}
_IDIOM = re.compile(_WHOLE.format("|".join(_AGAIN)) + rf"|\b{_LIMIT} (?=[$€£⚡]?{_NUMBER})")
_BREAK = re.compile(r"(?<!\d)[.,]|[.,](?!\d)|[;:!?…\n()\"“”„«»–—/]|\s-+\s|\b(?:but|ali|pero|aber|ma|mai?s(?! (?:de|que|tarde|barato)\b))\b")
_MEANING = re.compile(r"(?s)(.*\S)\s*\(([^()]+)\)\s*[.!]?")
_WHY_NOT = re.compile(r"\b(?:why not|zasto (?:da )?ne|sto (?:da )?ne|por que n(?:o|ao)|warum nicht|pourquoi pas|perche no) ?\?")   # a question that says yes
_STRANGE = re.compile(r"[^\w\s$€£⚡'.,;:!?…()\"“”„«»–—/&%+*¡¿、。，！？-]")   # a sign that is no word can say no, such as a cross
_UNFINISHED = re.compile(r"(?:\b(?:but|ali|pero|aber|ma|mais|mas|however)\W*|\.\.+\s*|…\s*)$")   # something was still to come
_LONGEST = 400   # characters. Whoever says more than that says more than a yes


def _bare(words: str) -> str:
    """The words without the marks between them. A point within a number stays."""
    return " ".join(re.sub(r"(?<!\d)[.,]|[.,](?!\d)|[^\w\s$€£⚡'.,-]|(?<!\w)-|-(?!\w)", " ", words).split())


def _kinds(part: str) -> list[str]:
    """What a part of the message is made of, each time the longest piece that is known. The first piece that nobody knows ends it."""
    left, kinds = part, []
    while left:
        end, kind = max(((m.end(), kind) for kind, patterns in _PARTS.items() for one in patterns if (m := one.match(left))),
                        key=lambda piece: piece[0], default=(len(left), UNKNOWN))
        kinds.append("unclear" if kind == "praise" and "order" in kinds else kind)
        left = left[end:].lstrip()
    return kinds


def _understood(words: str) -> bool:
    """Whether the whole message is made of known pieces, and at least one of them is a yes or a choice."""
    if len(words) > _LONGEST or _STRANGE.search(words) or _UNFINISHED.search(words) or re.search(r"[?？]", _WHY_NOT.sub("", words)):
        return False
    words = re.sub(rf"[,;]\s*(?={_NOTHING_MORE}(?!\w))", " ", words)   # "up to $5, nothing more" is one sum
    kinds = {kind for part in _BREAK.split(words) for kind in _kinds(_bare(part))}
    says = kinds & {"yes", "order", "praise", "choice"}
    return bool(re.fullmatch(r"[abc\d]", _bare(words))) or bool(says) and not kinds - says - {"sum", "beside"}


def _refusal(words: str) -> str:
    """Why these words stay a refusal, or nothing. A no counts for its own part of the message."""
    words = _IDIOM.sub(" ", words)
    if _STAYS[LOOK].search(_bare(words)):
        return LOOK
    for part in map(_bare, _BREAK.split(words)):
        if why := next((why for why in (FREE, REFUSED, DEPENDS) if _STAYS[why].search(part)), ""):
            return why
        kinds = _kinds(part)
        if not {UNKNOWN, "choice"} & {*kinds} and (why := next((why for why in (FREE, LOOK, REFUSED) if why in kinds), "")):   # "ok wait" is a wait
            return why
    return ""


def why_not(said: object) -> str:
    """Why these words are no yes, or nothing when they say yes."""
    text = str(said or "").strip()
    if not text or (text[:1] == "<" and text[-1:] == ">"):   # the place that a printed command leaves open for the person's words
        return UNKNOWN
    whole, meant = _folded(text), _MEANING.fullmatch(_folded(text))
    if _STAYS[FREE].search(whole) is None and _understood(whole):   # "yes, for $0" is all known, and pays nothing
        return ""
    told = bool(meant) and _understood(meant[2])
    return _refusal(meant[1] if told else whole) or ("" if told else UNKNOWN)


def sums(said: object) -> dict:
    """The most that a person's words let pay: `usd`, `credits`, or both, and whether it is meant for `each` part. Empty when they
    name no sum. A limit ("up to $5", "$5, nothing more") counts before any other sum in the same words, and the person's own words
    before their meaning in brackets."""
    text = _folded(str(said or ""))
    meant = _MEANING.fullmatch(text)
    return (_sums(meant[1]) or _sums(meant[2])) if meant else _sums(text)


def _sums(words: str) -> dict:
    found = []
    for one in _SUM.finditer(words):
        if one["of"] and one["next"]:   # the price of the thing in the film, such as "the $20 shoes"
            continue
        n, unit = one["n1"] or one["n2"], one["sign"] or one["unit"]
        credits = unit == "⚡" or bool(re.fullmatch(_CREDITS, unit))
        value = (float(_WORDS[n]) if n in _WORDS else _value(n, credits)) / (100 if unit.startswith("cent") else 1)
        if _UNDER.search(words[:one.start()].rstrip() + " "):
            value -= 1 if credits else 0.01
        limit = bool(_AT_MOST.search(words[:one.start()].rstrip() + " ") or re.match(rf"\W*{_NOTHING_MORE}", words[one.end():]))
        found.append(("credits" if credits else "usd", value, limit))
    out = {}
    for kind in ("usd", "credits"):
        mine = [(value, limit) for what, value, limit in found if what == kind]
        if mine:
            out[kind] = max(value for value, limit in mine if limit or not any(bound for _, bound in mine))
    return {**out, **({"each": True} if out and _EACH.search(words) else {})}


def _value(number: str, credits: bool) -> float:
    """A number as people write it. Three digits behind a comma, or behind a point in a number of credits, are thousands."""
    number, k = number.removesuffix("k"), 1000 if number.endswith("k") else 1
    whole = re.fullmatch(r"[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?" + (r"|[1-9]\d{0,2}(?:\.\d{3})+" if credits else ""), number)
    number = re.sub(r"[.,](?=\d{3}(?:\D|$))", "", number) if whole else number.replace(",", ".")
    parts = number.split(".")
    return float("".join(parts[:-1]) + "." + parts[-1] if len(parts) > 1 else number) * k
