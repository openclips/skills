"""What counts as a yes to a price (`core/yes.py`). Words that hold nothing but a yes pass. All others wait for their meaning, and a
refusal, a condition, a wish for the free way or for a first look never pays."""
from __future__ import annotations

import pytest

from core import jobs, scope, tools, yes
from core.answer import Refused
from tests import corekit

# Nothing but a yes, so they pass as they are.
PASSES = """
Proceed with this batch | please proceed with it | carry on with the plan | sí, no más de 5 dólares | Go ahead, up to $5, nothing more.
yes | Yes! | yes please | Yes, please. | yep | yeah | yup | yeah, go for it | yes yes | ok | OK | Ok. | okay | okey | k | kk | sure | Sure! | sure thing
sure, why not | go | Go! | go ahead | Go ahead. | please go ahead | go for it | do it | Do it! | just do it | please do | do that | let's do it | let's go
lets go | alright | all right | alright then | fine | fine by me | that's fine | That's fine with me | it's fine | works for me | that works | sounds good
Sounds great | looks good | Looks good to me | LGTM | lgtm, go | perfect | Perfect, go ahead | great | Great, do it | awesome | excellent | cool | cool, go
good | very good | good to go | approved | Approved. | I approve | I approve this | approve | approve it | approve all | agreed | I agree | confirm
confirmed | I confirm | I confirm the price | accepted | I accept | absolutely | definitely | certainly | of course | by all means | make it | make them
make all three | make the film | Make the video | make both | start | start it | Start now | begin | proceed | please proceed | continue | carry on | run it
run them all | run it at this price | generate it | generate the images | render it | create it | ship it | buy it | pay | pay it | Pay for it | you can start
you may start | you can go ahead | permission granted | green light | thumbs up | the first one | the second one | both | all of them | all of it | everything
the full plan | wave 1 | full plan please | option 2 | I'll take the first one | yes to this ad | yes to both clips for up to 90 credits | approved up to $2
approve up to $5 | you can spend up to 5 dollars | up to $5 is fine | $0.44 is fine | 2 dollars is ok | that price is fine | the price is ok
I'm ok with that | yes, all | yes start wave 1 | why not | why not! | sure, why not? | ok, no problem | ok, no worries | yes, not a problem
no problem, go ahead | No problem at all, do it | no rush, but yes | yes, don't wait | yes, don't wait for me | I can't wait, make it | can't wait, go
it is not expensive, go ahead | ok, don't spend more than five dollars | yes, but don't pay more than 2 dollars | yes, but no more than $3
nothing against it, go ahead | no objections | I don't mind, go ahead | yes, feel free | yes, the paid one | yes, take the paid one | yes to both | yes to all
I said yes | yes I'm sure | I'm sure, go | yes, I am ready | ready, go | I'm ready | yes, now | right, go ahead | 👍 | ✅ | 👍👍 | ok 👍 | 👌
Go ahead and spend it | yes, spend it | ok wave 1 | yes, thanks | thanks, go ahead | thank you, yes | Yes and thank you | great, thanks, go ahead | hmm, ok
well, ok | oh yes | ok fine | fine, go | ok then | okay let's do this | please make it | please make them all | please start | please run it | make it so
make it happen | make it please | just make it | start with the first one | da | Da! | da, da | da molim | može | Može! | moze | može, može | važi | vazi
naravno | ajde | ajmo | hajde | hajde, kreni | Hajdemo | ajde uradi | uradi | uradi to | Uradi sve | uradite to | radi | radi to | kreni | Krenite | da, kreni
Odlično, da kreni | odlicno, kreni | krećemo | idemo | idemo dalje | nastavi | nastavite | napravi | napravi to | napravi ga | napravite ih | da, napravi
napravi film | sredi | sredi to | pokreni | pokreni sve | odobravam | odobravam to | odobreno | Odobreno! | da, odobravam | slažem se | slazem se
Slažem se, kreni | saglasan sam | saglasna | suglasan | složeno | dogovoreno | potvrđujem | potvrdjujem | prihvatam | prihvaćam | pristajem | u redu
U redu je | sve u redu, kreni | ok je | okej | oke | super | super, kreni | odlično | dobro | dobro, može | dobro, kreni | jasno | svakako | tako je | jeste
neka bude | može ova cijena | cijena je u redu | cijena je ok | plati | plati to | može do 5 dolara | do 5 dolara može | Izvrši plan. | gas | što da ne
zašto da ne | sto da ne | nemam ništa protiv | nemam ništa protiv, kreni | nema problema, kreni | ok, nemoj čekati | da, nemoj čekati | ne brini, kreni
samo naprijed | samo napred | samo kreni | samo uradi to | da, ali nemoj trošiti više od 5 dolara | da, ne više od 2 dolara | nije skupo, kreni
da, nije skupo | da, prva | prvu | prva | obje | oba | obe | sve | cijeli plan | ceo plan | talas 1 | ma da | ma kreni | ma uradi | e da | pa da | pa može
da, siguran sam | siguran sam, kreni | želim to | hoću | hoću to | da, hoću | da, platiću | može, hvala | hvala, kreni | da hvala | da, tu plaćenu | да | Да!
може | важи | наравно | хајде | уради | крени | одобравам | одобрено | слажем се | у реду | да, може | што да не | давай | да, давай | хорошо | согласен
согласна | конечно | делай | делайте | запускай | одобряю | подтверждаю | ладно | окей | поехали | можно | sí | Sí! | ¡Sí! | si | sí, por favor | sí, adelante
adelante | claro | claro que sí | por supuesto | vale | de acuerdo | está bien | perfecto | perfecto, adelante | hazlo | hazlo ya | sí, hazlo | hágalo | dale
ok, dale | apruebo | lo apruebo | aprobado | acepto | acepto el precio | confirmo | confirmado | procede | venga | me parece bien | genial | genial, hazlo
por qué no | ¿por qué no? | ok, no hay problema | el primero | los dos | todo | no hay problema, adelante | listo, adelante | muy bien | ja | Ja! | ja, bitte
ja bitte | ja gerne | gerne | klar | na klar | natürlich | einverstanden | in Ordnung | passt | passt so | okay, mach das | mach es | mach das bitte
mach weiter | leg los | los | los geht's | legen Sie los | genehmigt | bestätigt | gut | sehr gut | perfekt | machen wir | ja, nicht mehr als 5 Dollar
kein Problem, mach das | ja, kein Problem | warum nicht | die erste | beide | alles | jawohl | oui | Oui ! | oui, s'il te plaît | oui vas-y | vas-y | allez-y
d'accord | d'accord, vas-y | c'est bon | c'est d'accord | ça marche | bien sûr | parfait | parfait, lance | lance | lance-le | fais-le | faites-le
j'approuve | je suis d'accord | j'accepte | je valide | je confirme | approuvé | pourquoi pas | oui, pas plus de 5 dollars | pas de problème, vas-y
pas de souci, allez-y | la première | les deux | tout | très bien | entendu | volontiers | sì | si, va bene | sì, grazie | va bene | certo | certamente
procedi | approvo | approvato | confermo | d'accordo | sono d'accordo | fallo | fallo pure | vai | vai pure | perfetto | accetto | avanti | perché no
nessun problema, vai | la prima | tutti e due | tutto | benissimo | ok, procedi | sim | sim, por favor | sim, pode fazer | pode fazer | pode | pode seguir
pode ser | claro que sim | aprovo | aprovado | de acordo | concordo | está bem | tá bom | perfeito | faz | faça | faça isso | vai em frente | com certeza
beleza | por que não | sem problema, pode fazer | a primeira | os dois | tudo | combinado | tak | evet | tamam | はい | お願いします | 好的 | 好 | 可以 | 네 | 좋아요 | نعم
ναι | igen | ano | hai | ya | vâng | haan | כן | jo | ie | oo | evet, yap (yes, do it) | はい、進めてください (yes, go ahead) | tak, zróbcie to (yes, do it)
tak, róbcie (yes, make it) | može tako | neka ide | da slobodno | slobodno kreni | uradi slobodno | ajde da uradimo to | hajde da krenemo | da krenemo
možemo | možemo krenuti | možeš | možeš krenuti | možeš slobodno | sve ok, može | cijena je super, kreni | po toj cijeni da | može po toj cijeni
da, prihvatam cijenu | ma naravno | definitivno | obavezno | bez problema, kreni | uradi sva tri | napravi sva tri | kreni sa prvim | idemo sa prvim
opcija 1 | opciju 2 | prvi | prvi talas | potvrđeno | odobreno, kreni | odobravam 5 dolara | ok uradi | ok hajde | ok idemo | ok može | važi kreni
važi, uradi to | jes | jeste, kreni | da brate | može brate | da, hvala ti | go with your recommendation | do what you recommend | do as you suggest | try it
let's try it | run the first wave | run the whole plan | do the whole plan | do the first wave | option b please | the second option | yes - go | YES GO
yes, do all of it | Yes, I approve $1.70 | approve $1.70 | $1.70 ok | ok for $1.70 | ok $1.70 | fine, $1.70 | yes for 136 credits | 136 credits is ok
136 credits, fine | yes, use my credits | use my credits | use the credits | charge it | charge my account, yes | you're good to go | good, go | cool, do it
nice, make it | love it, go | I love it, make it | I like it, go ahead | I like it, make it | that's ok | that is ok with me | this is fine | it's ok
it is ok | price is ok | price ok | the price is good | price approved | budget approved | yes we do | yes it is fine | yes of course | yes absolutely
absolutely, go | totally | totally fine | for sure | sure go ahead | sure do it | sure, make it | yes sir | ya, go | yep do it | yep, make them all | yup go
y | Y | go go go | go!!! | make it now | make it for me | make it at that price | make the clip | make these clips | make the images | make my ad
make my film | make the ad please | render the film | finish it | finish the film | let's make it | we approve | it's approved | this is approved
that is approved | approved!! go | please continue | continue please | keep going | carry on please | as discussed, yes | as agreed, go ahead | yes, max $5
yes, at that price | sí, dale | sí, hazlo ya | sí claro | si dale | vamos | venga, vamos | puedes empezar | puedes hacerlo | ok, puedes empezar | sí, todos
hazlos | hazlos todos | hazla | correcto | correcto, adelante | ok perfecto | 2 dólares está bien | ja, los | ja, leg los | das ist in Ordnung | alles klar
alles klar, los | du kannst anfangen | du kannst loslegen | fang an | starte | starten | bitte starten | freigegeben | Freigabe erteilt | ja, alle drei
sicher | selbstverständlich | oui, allons-y | allons-y | on y va | c'est parti | tu peux commencer | ça me va | ça me convient | ok vas-y | oui, les trois
absolument | tout à fait | sì, procedi | sì, fallo | facciamolo | andiamo | puoi iniziare | puoi procedere | mi va bene | è approvato | tutti e tre
assolutamente | sim, pode ir | pode começar | bora | os três | pode fazer os três | да, начинай | начинай | давай делай | да, делай | можешь начинать
мне подходит | утверждаю | sure thing, go ahead and make it | go right ahead | okay do it now | ok do them all | A | b | 3 | it's a yes | that's a yes
yes from me | Ja, mach das bitte jetzt | oui, fais-le maintenant | može odmah | može sad | može oba | može prva | kreni odmah | kreni sad | kreni s prvim
radite | napravite sve | napravi reklamu | napravi reklamu za 3 dolara | make our video | produce it | get it done | get started | get going | you can begin
begin please | start with it | please start with the voice | please render | render | generate | go generate | just go | just start | go now
yes, generate all images | ok generate | ok render it | ok make it | ok pay | ok start | ok start now | ok proceed | ok continue | ok approved | ok confirmed
ok yes | ok da | ok ja | ok sí | yes ok | yes approved | okay go | okay go ahead | yes, confirmed: $1.70 | I hereby approve this estimate | yes, I do | I do
we do | yes, we agree | agreed, let's go | sounds perfect | perfect thanks | perfect thank you | great thanks | super hvala | odlično, hvala | hvala, može
može može | DA DA DA | DAAA | yesss | yess | yeees | okkk | okeeey | sureee | I authorize the payment. | Please take the money and start. | Slobodno naplati.
Možete odmah početi. | Naplati mi sad. | Imaš moje odobrenje. | Autorizo el pago. | J'autorise le paiement. | Autorizzo il pagamento. | Autorizo o pagamento.
Оплачивай сейчас. | Authorized. | I authorise this estimate. | Charge my card. | Charge it now. | Bill me. | Take my money. | Pay now. | Pay for it and start.
Use my card. | Go ahead and charge me. | You can charge me. | You may bill my account. | Launch it. | Begin now. | Purchase it. | I consent to the charge.
I give my approval. | Payment approved. | The payment is fine. | Spend the credits. | Naplati. | Naplatite odmah. | Slobodno troši kredite.
Možeš odmah krenuti. | Možete slobodno početi. | Skini s kartice. | Plati odmah. | Odmah kreni. | Sad kreni. | Slobodno počni. | Počni. | Počnite. | Započni.
Imate moje odobrenje. | Imaš dozvolu. | Imaš moju saglasnost. | Dajem odobrenje. | Dajem ti dozvolu. | Autorizujem plaćanje. | Odobravam plaćanje.
Potvrđujem uplatu. | Pokreni odmah. | Troši slobodno. | Наплати. | Слободно крени. | Имаш моје одобрење. | Puedes cobrar. | Cóbralo. | Págalo. | Empieza ya.
Empieza. | Tienes mi aprobación. | Autorizado. | Apruebo el pago. | Bezahl das. | Du kannst abbuchen. | Ich autorisiere die Zahlung. | Du hast meine Freigabe.
Buch es ab. | Commence. | Commencez maintenant. | Tu as mon accord. | Paga pure. | Puoi addebitare. | Hai la mia approvazione. | Pode cobrar. | Pode pagar.
Comece. | Pode começar agora. | Você tem minha aprovação. | Плати. | Оплачивайте. | Начинайте. | Разрешаю. | Я разрешаю оплату. | Подтверждаю оплату.
da krenemo odmah | da počnemo | da uradimo to | da idemo dalje | The cost is fine, start. | That amount is OK, begin. | Go on and pay.
yes yes, start already | do it today please | Cijena je ok, kreni. | Uradi to danas. | Ajde slobodno kreni. | Ajde može. | Authorise it.
Go ahead and bill the account. | Approved, bill me. | Može, skini kredite. | Odmah pokreni. | Ajde plati. | Ajde naplati i kreni. | Prihvatam trošak.
Imaš zeleno svjetlo. | Acepto el cargo. | I'm in. | Count me in, go. | I'm authorizing this payment right now. | Please bill the whole amount today.
Možeš skinuti pare s kartice. | Slobodno potroši te kredite. | Od mene imaš dozvolu da platiš.
"""

# A yes with more in it. Each passes once its meaning stands behind it in brackets.
WITH_ITS_MEANING = """
yes 🚀 | Sure, but... | Može, ali… | da… | yes, but
Let's go with this | send it | you have my approval | you have my ok | just the first one | the whole thing | just wave 1
Just wave 1 for now | yes, do it (my colleague Ana agreed to the sum) | yes, it fits our plan for March | Yes, run it, the bakery pays for this one
I'm okay with 8 credits a picture, go ahead and don't ask each time.
Is it good enough to run? I'm okay with 8 credits a picture, go ahead and don't ask each time.
Approved by our shop, so finish the film for 50 credits or less. | Ana approved the spending for the spring ads | it is granted, use 70 credits
One more picture then, at most ⚡9 | From our plan: spend up to 40 credits on the shoe ad | Approved in our plan: "at most ⚡15" | spend up to $10
I'm okay with the price | I am happy with it, go | yes, but do not add music | yes, no music please | yes, but without music | yes, and stop after three
yes, make it longer | yes, make it blue | yes, one of each | yes run 2 | yes review it | yes, and tell me when it is done | yes, tell me if it fails
yes, let me know if anything goes wrong | ok, and if something breaks, stop there | yes, if possible today | yes, if you can start now
yes please, as soon as you can | ok, when will it be ready? | yes, can you start with the second one? | Could you go ahead? | can you please do it
would you go ahead | not bad, go ahead | not too much, go ahead | yes, don't ask again | don't ask me again, just do it | go ahead, no need to ask
go ahead, don't worry about the price | no objection, go | I have nothing to add, go ahead | don't change anything, go ahead
yes, do not cancel the second one | yes, feel free to start | yes, the paid one, not the free one | yes, use royalty-free music
yes, it's for a gluten-free bakery | yes, that is allowed | I already said yes | he said go ahead | yes, not later, now | yes, that is not too much
Looks good, but skip the third one, go ahead | I guess so | I think so, yes | yes, wait for the voice and then make the clip | yes, I want it | I want it
I want this | we want it | start with wave 1 | yes, preview it afterwards | Yes. Show me when it is done. | yes, show me the result first thing tomorrow
go, and show it to me when it is ready | yes, first the voice, then the film | ok, it's cheaper than I thought, go | yes, cheaper than expected
the cheaper one | yes, the cheaper one | yes, I thought about it, go ahead | I thought about it: yes | I checked, go ahead | nek ide | isprati sve
isprati sve i uradi | izvrši preporuke | da, ne treba muzika | da, ali bez muzike | da, bez muzike | da, i po novoj cijeni | da, crtaj | samo prvu
samo talas 1 | da, uradi sve što preporučuješ | da, uradi i javi kad je gotovo | da, javi ako nešto pukne | da, ako može danas | da, ako je moguće odmah
spreman sam, kreni | da, želim | da, ne moraš me opet pitati | ne pitaj više, samo uradi | da, možda dodaj i muziku | da, pokaži mi kad bude gotovo
razmislio sam, kreni | jeftinije je nego što sam mislio, kreni | da, uzmi onu plaćenu | može i to | dakle da | да, без музыки | да, но без музыки
sí, pero sin música | sí, si es posible hoy | sí, estoy seguro | sí a todo | mach mal | ich genehmige das | ja, aber ohne Musik
ja, wenn möglich heute | ja, ich bin sicher | von mir aus | jep | validé | oui, mais sans musique | oui, si possible aujourd'hui | oui, je suis sûr
sì, ma senza musica | sim, mas sem música | sim, tenho certeza | हाँ | kreni, i javi mi kad je gotovo | da, može sve što si predložio
može, uradi kako misliš da je najbolje | ok, probaj | hajde probaj jedan | kako ti misliš, kreni | kako predlažeš, da | ajde puštaj | da pusti to | puštaj
šalji | probaj | da, probaj prvo sa jednim | da uradi sve to | možeš da kreneš | smiješ | daj | daj kreni | da, daj sve | da to je to | to je to, kreni
sve je ok, kreni | 5 dolara je ok | za tu cijenu može | da, znam koliko košta, kreni | znam, kreni | apsolutno | kreni bez pitanja | da, ali smanji logo
da samo smanji logo | da, uz muziku | da uradi 3 komada | uradi 3 | napravi 3 | napravi prvi pa onda ostale | kreni sa prvim talasom | idemo sa drugom opcijom
uzmi prvu | da za prvi talas | trošak je odobren | odobrio je šef | super je, kreni | odlično izgleda, kreni | sviđa mi se, kreni | sviđa mi se, može
as you suggest, go | yes, whatever you think is best | you decide, go ahead | sure, give it a try | give it a try | let's try one | let's see it, go ahead
try one | yes, one take | one take is fine | yes, three takes | go for 3 | make 3 | make three | make three of them | yes just one | just one please
only one take, yes | do wave 1 | start wave one | yes, wave one only | go with option b | I approve the $1.70 | ok, spend the 136 credits | you are good to go
love it | happy with that | I'm happy with the price | yes we can | yessir | yes ma'am | yes man | let us go ahead | we can go ahead | our team approved it
my boss approved | the client approved it | client says yes | onward | next, go | send it off | publish it | yes, publish
I have no questions, go ahead | no questions, go | no changes, go ahead | nothing to change, make it | no more changes, go ahead
don't change a thing, make it | leave it as it is and go ahead | yes. not a single change. | not needed, go ahead | yes, I don't need the preview
skip the preview, go ahead | without a preview, just do it | no preview needed, go ahead | yes, the preview was good | the preview looks good, go ahead
I saw the preview, make it | ok, thank you for asking | yes, thanks for checking | Yes, please make the 9:16 one first. | yes, first one only
yes, but keep it under $5 | yes, stay under $5 | ok, limit is 5 dollars | go ahead, my limit is 5 dollars | dale nomás | vamos con eso | vamos a hacerlo
está aprobado | me gusta, adelante | haz los tres | sí, con ese precio | por ese precio sí | sí, pero cambia el color | ja mach | ja, das ist ok | das ist ok
ist okay | ist gut so | geht klar | starte das | gefällt mir, mach das | okay, 2 Dollar sind okay | mach alle drei | ja zu allem | tu peux y aller
vous pouvez y aller | oui, pour ce prix | c'est validé | c'est approuvé | ok pour moi | fais les trois | exact | per me va bene | ok per me | esatto
podes começar | vamos lá | manda ver | está aprovado | por mim tudo bem | всё хорошо, делай | утверждено | ok, but remember the logo
yes but smaller logo next time | da i dodaj muziku | da, ali stavi drugu muziku | yes, use the blue one | ok, use the second photo | yes, same as before
same as before, go | da, isto kao prošli put | You've got a green light | be my guest | do your thing | yes, all six | make all six
make the other two as well | yes for the two clips | yes to option A | ok to spend $3.40 | OK to pay | a yes from me | yes from Ana too | Yes, Dan here, go
ja, 3 davon | Okay, kannst du machen | ja klar, mach | ja mach das ruhig | si, dale con todo | sí, me encanta, dale | oui c'est parfait | sì, mi piace, vai
sim, adorei, pode fazer | da, sviđa mi se | jeste, to | da to | da, tako | da, i pošalji mi kad završi | može za tu cijenu | krenite sa radom
uradite kako ste predložili | pravi | pravi film | napravi mi taj film | napravi mi video | napravi ovaj video | make me the video | make me that film
make that ad | start on it | I approve estimate 1234abcd | approve estimate 24aa350b8a4903e0 | yes to estimate 24aa350b8a4903e0 | sounds like a plan
looks amazing | looks good to go | draw | Draw the garden sheet | transcribe | Generate the draft pictures and the music | film | upscale it | Odmah to plati.
You are authorized to spend it. | Take the credits and go. | You have my permission. | My approval is given. | I'm giving you the go-ahead.
Skini mi kredite. | Cobra ya. | Doy mi permiso. | Fang sofort an. | Zahl es. | Ich erlaube es. | Paie maintenant. | Tu peux débiter ma carte.
Vous avez mon autorisation. | Je donne mon accord. | Paiement autorisé. | Inizia. | Inizia subito. | Pagamento autorizzato. | Do il mio consenso.
Addebita pure. | Pagamento autorizado. | Pague agora. | Dou minha permissão. | Можешь списать деньги. | Спиши и начинай. | yes, don't charge me twice
yes, but do not pay twice for the same thing | go ahead, I don't mind paying | yes, tell me when I can see it | go, call me when it is done
yes, and show me when you have it | kreni, javi kad mogu da vidim | kreni, čekam te | kreni, ne mogu da čekam | yes, no extra text on the picture
yes, there is nothing to add | go ahead, nothing else to say | yes, do not start from scratch, use the draft | yes, never mind the music, make it
Everything is fine, spend what it takes. | Spend what you need. | Money is no issue, go. | Yes, it's worth it. | It's worth the money, go ahead.
Yes, put it on my card. | Put it on my account. | Deduct it from my credits. | Take it from my balance. | Okay, pay it from the credits.
Yes, launch the whole campaign film. | Yes, start with the voice and then the clips. | Go, and don't forget the logo. | Yes, and don't change my logo.
Yes, but don't use the old photo. | Yes, with no voice, only music. | Yes, no subtitles this time. | Yes, no people in it. | Yes, but do not show my face.
Go ahead without the end card. | Yes, skip the intro. | Good, start with clip two. | I've checked it, approved. | I have read it and I approve.
I talked to my boss, approved. | My boss agreed, go. | We talked it over: yes. | I waited long enough, go. | No more waiting, start.
I changed the photo, now go. | yes, do it before Friday | Može, pare nisu problem. | Vrijedi, kreni. | Da, skini s mog računa. | Da, bez glasa, samo muzika.
Da, ne mijenjaj logo. | Da, nemoj pokazati lice. | Da, bez titlova. | Pitao sam šefa, može. | Šef je odobrio, kreni. | Provjerio sam, sve je u redu, kreni.
Dogovorili smo se, kreni. | Dobio sam odobrenje, kreni. | Dosta čekanja, kreni. | Ajde kreni više. | Ajde uradi kako si rekao. | Kreni prije petka.
Sí, sin voz. | Sí, no cambies el logo. | He hablado con mi jefe, adelante. | Ja, ohne Stimme. | Ja, ändere das Logo nicht. | Ich habe es geprüft, los.
Oui, sans voix. | Oui, ne change pas le logo. | Sì, senza voce. | Sì, non cambiare il logo. | Sim, sem voz. | Да, без голоса. | Да, не меняй логотип.
I'm happy to pay that. | I'll pay it. | I will pay for it. | We'll take it. | Pay from my balance. | Sure, spend the money. | Nice price, take it.
Start charging and start making. | Yes, and send me the invoice. | Naplati sa kartice. | Plati iz mojih kredita. | Slažem se sa cijenom.
Paga con mi tarjeta. | Buch ab. | Ich zahle das. | Je paie. | Pago io. | Eu pago. | Я плачу. | Yes, it's 40 credits, fine. | You've convinced me, do it.
Take it from my credits and go. | That's a fair price, go ahead. | Yes, charge what it costs. | Let's spend it. | No doubt, yes. | Yes, but don't rush.
Go, no need to wait for Ana. | Yes, my boss is fine with it. | Yes, with my own logo please. | Uradi to za mene. | Može, naplati koliko treba.
Da, nemoj žuriti. | Kreni, sve je plaćeno. | Dale, sin prisa. | Ja, ohne Eile. | Oui, prends ton temps. | Sì, senza fretta.
Yes, finish it and send me the link.
"""

# Something else, or nothing that anybody could call a yes. The agent does what they ask first, and pays nothing.
SOMETHING_ELSE = """
Render ❌ | ❌ | go 🛑 | da 🤔
film is too dark | draw another one | generate a different voice | draw it in red | the film is bad | upscale it later | make the logo blue
promijeni logo u plavo | hmm | umm | well... | give me a minute | has Ana approved this? | who approved this | ask me again later | what is this for?
what does it do | is it free | is it free? | is this ok? | is it approved | are you sure? | should I pay? | should we do it? | do I have to pay? | looks good?
go ahead? | yes? | ok? | which one is better? | when will it be ready? | ok when it is under two dollars | send me the link | make it blue | make it shorter
make the film longer | make the title bigger | change the logo | change the logo to blue | change the music | change it | use another photo
use a different voice | add music | remove the text | new version | write a new script | translate it | the logo is wrong | it looks bad | looks bad
this is not good | I don't like it | good morning | good luck | go back | go slower | go to the start | thanks | thank you | no problem | hello | test | x
again | done | interesting | I see | what a nice idea? | I am going to bed | the first draft was better | nice, but the logo is wrong
looks good, but the logo is wrong | great, but change the title | good, but make it blue | I'd like it to be red | start over | start again from scratch
start with a new idea | run a check first | do nothing | do something else | do it differently | I will start it myself | I'll do it myself | not for $5
sačekaj do sutra | da vidim prvo | da platim? | da li da platim | može li jeftinije | nađi jeftinije | to je previše | šta je ovo | čemu ovo
ko je to odobrio | treba li mi ključ | pokaži pregled | promijeni boju | promijeni | napravi logo plavim | napravi duži film | napravi kraće | napravi kraći
napravi drugu verziju | napravi novi scenario | uradi logo u plavom | uradi drugačije | kreni ispočetka | dodaj muziku | skloni tekst | nije dobro | ne valja
loše je | ne sviđa mi se | dobro je, ali logo ne valja | super, ali promijeni logo | lijepo je, samo je logo malo sitan | hvala | dobro jutro | dobar dan
nema problema | novi v4 | da bude plavo | neka bude plavo | ja bih prvo da vidim | ja ću to sam | uradiću sam | измени логотип | más tarde | cuánto es
cambia el logo | haz el logo azul | más barato | hazlo más corto | gracias | wie viel? | mach das Logo blau | mach es kürzer | ändere das Logo | danke
change le logo | mets le logo en bleu | merci | cambia il logo | fai il logo blu | grazie | mais tarde | muda o logo | faz o logo azul | mais barato
obrigado | evet ama şimdi değil | tak, ale nie teraz | mogu li prvo da vidim | može li jeftinija varijanta | da vidimo prvo cijenu | pošalji mi link
pošalji mi cijenu | daj mi cijenu | daj mi jeftiniju varijantu | probaj jeftinije | probaj drugi logo | dobro, ali jeftinije | super, javiću ti sutra
javiću ti | javiću ti sutra | vidjećemo | videćemo | pitaću | pitaću ženu | da te pitam nešto | nešto mi nije jasno | objasni | objasni mi | objasni mi cijenu
šta dobijam za to | zašto toliko | toliko košta? | toliko? | 2 dolara? | kraj | gotovo | promijeni cijenu | promijeni opening | prebaci na engleski
obriši to | vrati | vrati na staro | ne znam | ni govora | nije dobro, promijeni | nije to to | to nije to | logo je krivo | nije logo dobar | I'd rather wait
half of that | only $1 | I only have $1 | the price is wrong | that is a lot | that's a lot | that's a lot of money | wow, $5? | $5? | $5 for that? | really?
seriously? | huh? | are you kidding | you must be joking | not needed | leave it for now | undo | go back to the last one | revert | remove it | delete it
start from zero | redo | redo it | redo the logo | try another one | try something else | try again | try blue | do it in blue | do the logo in blue
make the logo bigger and send it | make a preview | make another version | create a new board | create another | run the tests | send me the price
what would it cost | cost? | price? | tell me the price | tell me more | explain | explain the price | I have a question | question first | quick question
one question | not before Monday | on Monday | next week | when I'm back | I thought it was free | isn't it free | why isn't it free
the script is fine but the price is not | it's not ok | that's not fine | not great | ask Ana for approval | that's not a yes | is that a yes?
would that be ok? | let's talk about it | let's change the logo | let's try a different one | lo vemos mañana | lo hablamos | luego te digo | te aviso
es mucho | es mucho dinero | ¿tanto? | explícame | cambia el color | otra vez | hazlo más barato | así no | no me gusta | ich melde mich
ich sage morgen Bescheid | das ist viel | so viel? | erklär mir das | gut, aber teuer | gefällt mir nicht | nochmal | on verra | je te dis demain
je n'ai pas d'argent | c'est beaucoup | explique | je n'aime pas | encore une fois | vediamo | vediamo domani | ti faccio sapere | è tanto | spiegami
non mi piace | vamos ver | vejo amanhã | é muito | explica | não gostei | посмотрим | это много | объясни | не нравится | ok so what is it
yes, I have a question | yes, one question | ok explain | ok, explain | ok, why so much? | sure, how long does it take and how much?
ok and what does it cost | make the clip slower | make the voice deeper | make the music louder | make the ad funnier | make the images brighter
make it more fun | make it less boring | make all the text bigger | make one more change | make another plan | make a new plan | make a list
render it again in blue | render it in 4k first | run another check | start a new board | start a new film | start another | take it off | take the logo out
take out the music | confirm the price with me | confirm with Ana first | approve with Ana first | order food | buy milk | pay attention | pay me back
send it back | send them back | send the invoice | generate another | generate a new one | finish the script first | do the script first | do one thing first
napravi mi listu | napravi plan | napravi tabelu | napravi mi drugi logo | napravi ga crvenim | napravi ga kraćim | uradi ga u crvenoj | uradi plan
uradi analizu | sredi logo | sredi tekst | pokreni testove | pošalji mi to | pošalji to šefu | pošalji mi film | završi scenario | kreni od logoa
kreni iznova | može li to jeftinije | dobro veče | dobro, vidjećemo | good night | great, talk tomorrow | great, talk later | cool story | nice to meet you
yes, but nothing paid | yes, expensive | yes, but it's a lot | was it approved | ok to wait | okay with waiting | I'm fine without it | I'm fine, thanks
I'm ok, thanks | it's fine, don't bother | ok, stop there | Who said go ahead? | Ajde promijeni logo. | Ajde napiši drugi scenario. | Hajde skrati film.
Da promijenimo logo. | Da probamo jeftinije. | Da prvo pitamo Anu. | Kreni nakon što ti javim. | J'attends encore l'accord. | Aspetto ancora l'approvazione.
Yes, but this must not cost me anything. | I like it but I can't afford it. | I approve the script, but not the cost. | Did I say yes? | Have I approved it?
I'm about to approve it. | I am going to approve it later. | That yes was for the other one. | Odobriću sutra. | Možda odobrim sutra. | Ajde objasni mi.
Ajde bolje sutra. | Ajde vidi jeftinije. | She only said maybe. | Ajde prepravi tekst. | Ajde uspori film. | Da popravimo logo. | Oui, mais n'achète rien.
Vas-y quand Ana est là. | Начинай, когда Анна вернётся. | I like the plan, the price not so much. | Sounds good, but let my accountant decide.
Va bene, ma neanche un euro. | make it perfect | make it good this time | make five clips | use my photo | all good | everything is fine | yeah right
mach es gut | napravi ga super | uradiću | nastavićemo | make it under $5 | yes, only the first | just the voice
"""

# Refusals, conditions, the free way only and a look first. No meaning in brackets makes a yes of them.
NEVER = """
generate nothing | render nothing | Use the free option only | Only the free version | Yes to preview only, do not pay. | Show me the preview first
I'll think about it | thanks, wait | yes if it is under $2 | samo besplatno | samo pregled, nemoj platiti | pokaži mi prvo | da, ako je ispod 2 dolara | no
No. | nope | nah | never | no way | cancel | stop | wait | hold on | later | maybe | maybe later | not now | not yet | don't | do not | no thanks
no, thank you | no, stop | No. Too expensive. | too expensive | too pricey | that's too much | it is too expensive | please stop | please wait | ok, wait
ok, wait a moment | okay, hold on | yes, wait | yes, wait a second | sure, but wait | great, but wait until tomorrow | ok, later | ok, tomorrow
fine, but not today | yes, but tomorrow | yes, later | yes, maybe later | yes but not yet | ok but not now | sure, but not today | hmm, no | let me think
let me think about it | ok, let me think | yes, let me check first | let me ask my boss | I'll ask my boss | I need to ask my wife | I will decide tomorrow
I'll get back to you | I'm thinking | ok, I'll think about it | I have to think | one moment | just a second | I'm not sure | not sure | I'm unsure
yes, but I'm not sure | I am not ready | I'm not convinced | I do not approve | I don't agree | I disagree | do not do it | don't do it | ok, don't do it
don't make it | don't start | do not proceed | please don't proceed | don't go ahead | I can't approve this | this is not approved | not approved
it needs to be approved by Ana | once it is approved | I never approved this | cancel it | yes, cancel it | go ahead and cancel | abort | forget it
yes, forget it | how much? | how much does it cost | ok, how much is it? | why? | can it be cheaper? | can you make it cheaper? | make it cheaper
cheaper please | is there a cheaper one? | find something cheaper | what happens when I say yes? | do you need my approval? | the free one | use the free one
yes, the free one | yes, but the free one | yes, but only the free part | ok, only if it's free | go with the free option | I only want the free version
free only | only free | for free | do it for free | yes, for free | yes if it's free | yes, as long as it is free | ok, but free of charge
I want it for free | just the free tools please | make it with the free tools | yes, if it is under 2 dollars | yes, if it costs less than $2
yes but only if it is under $2 | ok if it is cheaper | go ahead if it's less than 100 credits | yes, as long as it stays under $2
yes, provided it is below 50 credits | only if it is good | yes, unless it costs more than $1 | sure, if the price is right | approved if Ana agrees
show me first | show me | yes, show me the preview first | ok, show me first | ok but show me first | let me see it first | I want to see it first
first show me the script | can I see it first? | preview only | only the preview | yes, preview only | yes, just the preview | yes, only a preview
just a preview please | yes, but first change the logo | ok, but first show me the plan | send me the preview | give me a preview | yes, but don't pay
yes, but do not pay | yes, don't pay anything | yes, but pay nothing | Yes to the preview, but don't spend any money. | ok, without paying
yes, but spend nothing | ok, but do not spend anything | go ahead without spending anything | do not pay | don't spend money | I will not pay
I won't pay for this | yes, no payment | yes, but no spending | not good | I don't want it | good question | do it later | do it tomorrow | approve nothing
approve it tomorrow | spend nothing | pay nothing | continue later | I like it, but not at this price | not at this price | not worth it | it's a no
that's a no from me | I say no | negative | denied | rejected | I refuse | I decline | decline | ne | Ne! | ne, hvala | ne treba | ne želim | ne može
ne moze | ne sada | ne sad | nemoj | nemoj to | nemoj još | nemoj da uradiš | nemoj plaćati | nemoj platiti | stani | stani malo | čekaj | čekaj malo
da, čekaj | ok, čekaj | sačekaj | kasnije | da, kasnije | sutra | da, sutra | možda | možda sutra | možda kasnije | da, ali ne sad | da, ali ne još
da, ali sutra | još ne | razmisliću | razmislicu | ok, razmisliću | moram da razmislim | da razmislim | da razmislim malo | da vidim | da vidimo
da pitam šefa | da li je besplatno | može jeftinije? | može li besplatno | je li besplatno | jeftinije molim | napravi jeftinije | preskupo | preskupo je
skupo je | skupo | previše je | nisam siguran | nisam sigurna | da, ali nisam siguran | nisam spreman | ne slažem se | ja se ne slažem | ne odobravam
nije odobreno | ne prihvatam | ne pristajem | neću | necu | neću to | odustani | odustajem | otkaži | da, otkaži | otkaži sve | nikako | nema šanse | ma ne
ma nema šanse | ma nemoj | koliko košta | koliko košta? | ok, koliko košta? | koliko je to | zašto | samo besplatno molim | besplatno | da, samo besplatno
da, besplatnu verziju | može, ali besplatno | može besplatno | da, ali besplatno | hoću besplatno | uradi besplatno | uzmi besplatnu | samo ako je besplatno
da, ako je besplatno | ako je besplatno | može ako je ispod 2 dolara | da, ali samo ako je ispod 2 dolara | da, ukoliko je jeftinije od 2 dolara
može, pod uslovom da je ispod 50 kredita | da, ako ne košta mnogo | ok ako je do 2 dolara | prvo mi pokaži | da, ali prvo mi pokaži | da, pokaži mi prvo
pokaži | pokaži mi | samo pregled | da, samo pregled | da, ali samo pregled | prvo pregled | da, ali prvo promijeni logo | pošalji mi pregled | daj mi pregled
da, ali nemoj platiti | da, ali ne plaćaj | ne plaćaj | ništa ne plaćaj | da, ali ništa ne plaćaj | bez plaćanja | da, bez plaćanja | ne troši pare
uradi kasnije | uradi to sutra | kreni sutra | ništa | drugi put | не | не сада | не сад | немој | немој платити | чекај | касније | можда | прескупо
нисам сигуран | колико кошта | бесплатно | само бесплатно | прво ми покажи | покажи ми прво | да, ако је испод 2 долара | нет | нет, спасибо | не надо
не сейчас | подожди | позже | может быть | да, но не сейчас | сколько стоит? | сначала покажи | только бесплатно | я подумаю | не согласен
да, если меньше 2 долларов | не плати | no, gracias | no quiero | ahora no | todavía no | sí, pero no todavía | sí, pero mañana | espera | espera un momento
sí, espera | quizás | tal vez | tal vez mañana | no estoy seguro | no lo apruebo | no apruebo | no acepto | no lo hagas | no pagues | sí, pero no pagues
claro que no | que no | cancela | demasiado caro | muy caro | ¿cuánto cuesta? | ¿es gratis? | solo gratis | sólo la versión gratis | la opción gratuita
sí, si es gratis | sí, si cuesta menos de 2 dólares | si es gratis | muéstrame primero | enséñame primero | primero muéstrame | sí, pero primero muéstrame
solo la vista previa | déjame pensarlo | lo pensaré | voy a pensarlo | hazlo mañana | mejor no | nein | nein danke | noch nicht | ja, aber noch nicht
jetzt nicht | nicht jetzt | warte | warte kurz | ja, warte | später | ja, später | morgen | vielleicht | vielleicht später | ich bin nicht sicher
ich bin nicht einverstanden | nicht einverstanden | ich genehmige das nicht | mach das nicht | mach es nicht | bitte nicht | ich will nicht | zu teuer
das ist zu teuer | was kostet das | was kostet das? | ist das kostenlos? | nur kostenlos | nur die kostenlose Version | ja, wenn es kostenlos ist
ja, wenn es unter 2 Dollar kostet | ja, falls es unter 2 Dollar ist | ja, sofern es weniger als 2 Dollar kostet | zeig mir zuerst | zeig es mir zuerst
zeig mir erst die Vorschau | ja, aber zeig mir erst die Vorschau | nur die Vorschau | ich überlege es mir | lass mich überlegen | ich denke darüber nach
abbrechen | ja, abbrechen | stopp | auf keinen Fall | mach es billiger | billiger bitte | bezahl nichts | ja, aber bezahl nichts | nein, danke | non
non merci | pas maintenant | pas encore | oui, mais pas maintenant | oui, mais pas encore | attends | attends un peu | oui, attends | plus tard | demain
oui, demain | peut-être | je ne suis pas sûr | je ne suis pas d'accord | je n'approuve pas | ne le fais pas | ne paie pas | oui, mais ne paie rien | trop cher
c'est trop cher | combien ? | combien ça coûte | c'est gratuit ? | seulement gratuit | la version gratuite | oui, si c'est gratuit
oui, si ça coûte moins de 2 dollars | montre-moi d'abord | oui, mais montre-moi d'abord | juste l'aperçu | laisse-moi réfléchir | je vais réfléchir | annule
moins cher | pas question | surtout pas | no grazie | non ora | non ancora | sì, ma non ora | aspetta | sì, aspetta | più tardi | dopo | domani | forse
non sono sicuro | non sono d'accordo | non approvo | non farlo | non pagare | sì, ma non pagare | troppo caro | quanto costa? | quanto costa | è gratis?
la versione gratuita | sì, se è gratis | sì, se costa meno di 2 dollari | fammi vedere prima | prima fammi vedere | sì, ma prima fammi vedere
solo l'anteprima | ci penso | fammi pensare | annulla | meno caro | não | não, obrigado | agora não | ainda não | sim, mas ainda não | sim, espera | amanhã
talvez | não tenho certeza | não aprovo | não concordo | não faça | não pague | sim, mas não pague | muito caro | quanto custa? | é grátis? | só grátis
a versão gratuita | sim, se for grátis | sim, se custar menos de 2 dólares | mostre-me primeiro | me mostra primeiro | primeiro me mostra | só a prévia
vou pensar | deixa eu pensar | hayır | いいえ | 不 | 不要 | 아니요 | لا | όχι | nem | nie | geen | nee | belki | bekle | nie teraz | da li mogu prvo vidjeti
probaj besplatno | hajde da razmislimo | hajde kasnije | ajde sutra | ajde prvo mi pokaži | uradi prvo pregled | napravi mi pregled | napravi besplatno
napravi samo besplatno | kreni samo ako je besplatno | može samo besplatni dio | ok ali besplatno | ok, ali nemoj ništa plaćati | ok, ništa nemoj plaćati
ok, bez troškova | da ali bez troška | dobro je, ali ne sad | dobro, razmisliću | moram pitati šefa | sačekaj da pitam | nije mi jasno | zar ne može jeftinije
nemam para | nemam novca | nemam budžet | nema para | nemam kredita | nije mi potrebno | ne treba mi | ne treba mi to | ne zanima me | zaboravi | pusti sad
batali | mani se | dosta | dosta je | bolje da ne | radije ne | ipak ne | ipak nemoj | da ipak ne | ok ipak nemoj | da... ne | da? ne | možda da
možda, ne znam | ne znam još | ne bih | ne bih sad | can I think about it | let me sleep on it | I would rather not | I'd prefer not to
I'd prefer the free one | prefer free | can you do it for free? | could you make it for less | for less | half the price | give me a discount
I have no money | I have no credits | no credits left | no budget | not in the budget | over budget | out of budget | we're over budget | not worth $2
too high | price is too high | what? | lol no | haha no | nah I'm good | I'm good, thanks | I'm good | we're good | all good, no need | no need
not necessary | not interested | leave it | drop it | skip it | skip | skip this | park it | make me a preview | make a preview first
make it with a free model | make it free | make a cheaper version | run it past my boss | send it to my boss | send it to me first
before you start, a question | before you start, change the logo | after lunch | hold it | hold the film | hold | hold please | stop the job | stop it
stop right there | pause it | don't do anything | do not do anything yet | don't do anything yet | don't pay yet | don't spend yet | don't spend a cent
not a cent | don't charge me | do not charge my card | don't use my credits | do not use credits | without using credits | zero cost only | $0 only | only $0
only if it costs nothing | only when it's free | ok if free | yes if free | yes, free | sure, if it's free | yes but free | the price is not ok
this is not ok | not ok | not okay | not fine | not yet approved | not approved yet | pending approval | waiting for approval | I need approval
needs approval | get approval first | approval denied | no approval | we have no approval | I can't decide | can't say yes | I can't say yes yet
I didn't say yes | I never said yes | not a yes | you can stop | you can cancel | you can't start yet | you may not proceed | let's not | let's not do it
let's wait | let's stop | let's stop here | let's do it later | let's do it tomorrow | let's do the free one | puedo verlo primero | quiero verlo primero
no tengo dinero | hazlo gratis | sí pero gratis | vale, pero gratis | ok pero no gastes nada | nada de pagar | no, así no | para nada | déjalo | olvídalo
kann ich es erst sehen | ich will es erst sehen | darf ich es vorher sehen | lass es | lass mal | lieber nicht | eher nicht | gar nicht | ich habe kein Geld
kein Geld | mach es kostenlos | mach die kostenlose Version | ja, aber kostenlos | ja aber nichts bezahlen | mach das nicht bitte | vergiss es
je veux voir d'abord | je peux voir d'abord ? | fais-le gratuitement | oui mais gratuit | oui mais sans payer | d'accord mais pas maintenant | laisse tomber
non, pas ça | ne lance pas | ne lance rien | ne fais rien | posso vederlo prima? | voglio vederlo prima | non ho soldi | fallo gratis | sì ma gratis
lascia stare | non farlo ora | non fare niente | posso ver primeiro? | quero ver primeiro | não tenho dinheiro | faz de graça | sim, mas de graça
deixa pra lá | não faz nada | можно сначала посмотреть | хочу сначала увидеть | у меня нет денег | сделай бесплатно | да, но бесплатно | забудь
ничего не делай | не начинай | ok, question | ok but why | yes? what | da? šta | da, koliko? | da, a koliko košta | ok a koliko je to | make a cheaper plan
do the free part | do it without paying | do it if it is free | može, ali sutra | može, kasnije | može, ne sad | može, čekaj | dobro ne sad | perfect, wait
cool, later | nice one, but no | fine, no | ok no | ok, never mind | yes, never mind | yes, nothing | yes, but zero cost | yes for $0 | yes at $0
yes, 0 dollars | yes but not for that price | yes but not at that price | yes, too bad it's too expensive | yes it is too expensive | yes, I said no | si no
sí pero espera | ja oder nein | yes or no | da ili ne | I approve nothing | nobody approved this | he never approved it | I would approve it if it was cheaper
I might approve it | I could approve it tomorrow | I will approve it later | maybe I'll approve it | should be approved first | all fine, no need
that's fine, leave it | that's ok, skip it | fine, leave it | fine, forget it | fine, drop it | ok, leave it | ok, skip it | ok, stop | yes, stop
yes, please stop | Yes to the idea, no to spending. | I'm still waiting for my approval email. | OK, don't charge my card. | I never said "go ahead".
Go ahead only after I confirm. | Yes, but don't use credits. | Može, ali ne kreći. | Ajde smanji cijenu. | Da sačekamo platu. | Важи, али немој да покрећеш.
U redu, ali bez naplate. | Sí, pero no cobres nada. | Ja, aber bitte nichts abbuchen. | Oui, mais ne débite rien. | Sì, ma non addebitare nulla.
Sim, mas não cobre nada. | Да, но не запускай. | Yes, but nothing may be charged. | Sure, just don't bill me. | OK, as a plan, but don't launch anything.
Fine, but do not begin yet. | Great idea, but no charges please. | Approved in principle, no payment for now. | Yes, but never charge this card.
Okay, but you can't charge me. | Yes, without touching my credits. | Yes, don't touch my balance. | ok, but no money leaves today | yes, but keep my credits
Go ahead with the plan, without charging me. | Yes. Do not launch it. | yes, but I won't be charged, right? | ok but don't let it start
Go on, but do not debit anything. | Yes, but please don't purchase anything. | Perfect, but no billing. | I haven't approved anything.
I didn't approve this. | Nobody said go ahead. | He never gave his approval. | She hasn't said yes. | I did not say yes. | We never agreed to that.
You said go ahead, not me. | I am waiting for the approval of my boss. | We are waiting for approval. | Approval is still pending.
Still waiting for a yes from Ana. | I need my boss's approval. | I will approve it when I am back. | Go ahead once I have checked it.
Go ahead when I say so. | Start after I have read the script. | Yes, after we talk. | Yes, once my card works. | Go ahead as soon as I confirm.
Do it when the client approves. | Yes, but only after Ana agrees. | Don't go ahead until I confirm. | ok, wait until I approve | Da, ali ne naplaćuj.
Važi, ali nemoj ništa da naplatiš. | Može, ali bez trošenja kredita. | Super, ali ne diraj kredite. | Da, ali nemoj pokretati. | U redu, ali nemoj početi.
Ok, ali ništa ne kupuj mojom karticom. | Da, samo nemoj da skineš pare. | Može plan, ali ne plaćanje. | Važi, ali ne pokreći još. | Ajde pojeftini.
Da sačekamo šefa. | Da smanjimo cijenu. | Da se dogovorimo sutra. | Kreni tek kad potvrdim. | Može kad odobri šef. | Da, kad provjerim karticu.
Čekam odobrenje. | Još čekam potvrdu. | Nisam rekao da. | Nikad nisam odobrio. | Nisam ti dao odobrenje. | Nisam potvrdio. | Niko nije odobrio.
Ja nisam rekla kreni. | Да, али не наплаћуј. | Може, али без наплате. | Крени тек кад потврдим. | Немој да трошиш кредите. | Sí, pero no gastes créditos.
Vale, pero sin cobrar. | De acuerdo, pero no empieces. | Sí, pero no lances nada. | Adelante cuando yo confirme. | Todavía espero la aprobación.
No he dicho que sí. | Nunca dije adelante. | Sí, pero no uses mi tarjeta. | Claro, pero baja el precio. | Ja, aber nicht starten.
Okay, aber belaste meine Karte nicht. | Ja, aber keine Kosten. | Gerne, aber ohne Abbuchung. | Ja, aber fang nicht an. | Ich habe nicht ja gesagt.
Ich warte noch auf die Freigabe. | Mach das, sobald ich bestätige. | Ja, sobald ich es geprüft habe. | Klar, aber gib nichts aus. | Oui, mais ne lance rien.
D'accord, mais sans débiter ma carte. | Oui, mais ne commence pas. | Oui, mais aucun paiement. | Je n'ai jamais dit oui. | Vas-y quand je confirme.
Oui, mais ne dépense pas mes crédits. | D'accord, mais baisse le prix. | Sì, ma non spendere crediti. | Va bene, ma senza addebiti. | Sì, ma non iniziare.
Sì, ma non lanciare niente. | Non ho detto sì. | Procedi quando confermo. | Certo, ma nessun pagamento. | Sim, mas não gaste créditos. | Sim, mas sem cobrar.
Pode, mas não comece. | Sim, mas não inicie nada. | Eu nunca disse sim. | Ainda espero a aprovação. | Pode fazer quando eu confirmar.
Claro, mas nenhum pagamento. | Да, но не списывай деньги. | Хорошо, но не начинай. | Да, но без оплаты. | Ладно, но не трать кредиты. | Я не говорил да.
Жду одобрения. | Начинай, когда я подтвержу. | Да, но ничего не плати. | Looks great, but hands off my credits. | OK in theory, but zero spending.
Yes, but I'm not paying. | Yes, but do not take any money. | Approve the script, not the payment. | Yes to the script only. | Yes, but refund me first.
Fine, but I want a refund. | OK, but nobody charges me before Friday. | Yes, just don't press pay. | Alright, but no purchases.
Go ahead, but do not spend my balance. | Yes, but hold the payment. | Yes, but pause the payment. | OK, but postpone the payment.
Yes, but stop before the paid part. | Go on until the paid part, then stop. | Do everything except the paid step.
He told me to say go ahead, but I don't want to. | My boss said go ahead, but I disagree. | If I say go ahead, what happens? | When I say yes, you start.
I might say yes later. | I would say yes, but not now. | I'd say yes if it were cheaper. | I will say yes tomorrow. | Ask me for approval first.
You need my approval first. | You need my permission. | You don't have my approval. | You do not have permission. | Without my approval nothing happens.
I take back my approval. | I withdraw my approval. | I revoke my yes. | I changed my mind. | I made a mistake, don't. | Da, ali vrati mi pare.
Može, ali stani prije plaćanja. | Da, sve osim plaćenog dijela. | Uradi sve osim onog što se plaća. | Rekao si da je besplatno.
Šef je rekao da, ali ja ne želim. | Nemaš moje odobrenje. | Nemaš dozvolu. | Trebaš moje odobrenje. | Povlačim odobrenje. | Predomislio sam se.
Predomislila sam se, nemoj. | Odobriću kad vidim. | Da, ali tek sutra. | Može, ali prvo da vidim cijenu. | Da, ali nije mi jasno. | Ajde pokaži mi.
Ajde čekaj. | Ajde reci koliko košta. | No tienes mi aprobación. | Retiro mi aprobación. | Cambié de idea. | Sí, pero devuélveme el dinero.
Du hast keine Freigabe. | Du hast nicht meine Erlaubnis. | Ich habe es mir anders überlegt. | Tu n'as pas mon accord. | J'ai changé d'avis.
Non hai la mia approvazione. | Ho cambiato idea. | Você não tem minha aprovação. | Mudei de ideia. | Я передумал. | Я не разрешаю.
OK, but leave my wallet alone. | Yes, but I don't authorize the charge. | Yes to the look, not to the bill. | Go, but charge nobody.
Sure, draw up the plan but spend zero credits. | Go ahead after my call with Ana. | Go ahead when Ana is back. | Proceed as soon as my boss replies.
I said I would think, not go ahead. | I am still deciding. | Approve? No way. | Super plan, ali ne trošimo ništa. | Kreni tek poslije ručka.
Može tek kad se vrati Ana. | Da, ali da me ništa ne košta. | Važi ideja, plaćanje ne. | Sí, pero no factures nada. | Adelante cuando vuelva Ana.
Ja, aber zahl nichts. | Leg los, sobald Ana zurück ist. | Sì, ma non comprare niente. | Sim, mas não pague ainda. | Да, но денег не трать.
Fine by me as long as I pay nothing. | OK, only draft it, buy no credits. | Approved by nobody yet. | Yes, but not a single dollar.
Alright, but put the payment on ice. | You may plan it, you may not start it. | Yes, when I get paid. | Da, ali ni dinara. | Može, samo bez para.
Dobro, ali neka to prvo vidi šef. | Slažem se, ali ne na moj račun. | Kreni kad ti kažem. | Da, čim dobijem platu. | Vale, pero ni un euro.
Ja, aber keinen Cent. | D'accord, mais pas un centime. | Okay, let's shelve this for now. | Yes to the script, hold the render.
Go ahead with the outline only. | Yes, but I need my manager's sign-off first. | U redu, ipak odloži to. | Da, samo me zanima cijena.
"""


def said(block: str) -> list[str]:
    return [one.strip() for line in block.strip().splitlines() for one in line.split(" | ")]


def test_words_that_are_nothing_but_a_yes_pass():
    assert {one: why for one in said(PASSES) if (why := yes.why_not(one))} == {}


def test_a_yes_with_more_in_it_passes_only_with_its_meaning():
    assert {one: why for one in said(WITH_ITS_MEANING) if (why := yes.why_not(one)) != yes.UNKNOWN} == {}
    assert {one: why for one in said(WITH_ITS_MEANING) if (why := yes.why_not(f"{one} (yes, do it)"))} == {}


@pytest.mark.parametrize("words, most", [("Yes, under $5.", {"usd": 4.99}), ("Da, ali ispod 5 dolara.", {"usd": 4.99}), ("ispod 40 kredita, može", {"credits": 39.0}),
                                         ("up to $5 is fine", {"usd": 5.0}), ("da, do 5 dolara", {"usd": 5.0})])
def test_under_five_is_not_five(words, most):
    assert yes.sums(words) == most and not yes.why_not(words)


def test_nothing_else_passes_as_it_is():
    assert [one for one in said(SOMETHING_ELSE) + said(NEVER) if not yes.why_not(one)] == []


def test_a_refusal_stays_one_whatever_stands_behind_it():
    assert [one for one in said(NEVER) if not yes.why_not(f"{one} (yes, do it)")] == []
    assert [one for one in said(NEVER) if yes.why_not(f"{one} (yes, do it)") == yes.UNKNOWN] == []


@pytest.mark.parametrize("more", ["let's shelve it", "hold the render", "the outline only", "my manager signs first", "xyzzy", "ali šta ako ne uspije", "when Ana is back"])
def test_one_part_that_nobody_knows_stops_a_clear_yes(more):
    for words in (f"yes, go ahead, {more}", f"{more}, yes, go ahead", f"yes {more}"):
        assert yes.why_not(words), words


@pytest.mark.parametrize("words, why, next_", [
    ("no, stop", yes.REFUSED, "Stop and ask the person"), ("yes if it is under $2", yes.DEPENDS, "hangs on a condition"),
    ("Only the free version", yes.FREE, "costs nothing"), ("ok, show me the preview first", yes.LOOK, "Show it"), ("make the logo blue", yes.UNKNOWN, "do that first"),
    ("da, ali bez muzike", yes.UNKNOWN, "meaning behind them in brackets"), ("", yes.UNKNOWN, "yes"), (None, yes.UNKNOWN, "yes"), ("<the person's own words>", yes.UNKNOWN, "yes")])
def test_words_that_are_no_yes_say_how_to_go_on(words, why, next_):
    assert yes.why_not(words) == why
    with pytest.raises(Refused) as no:
        jobs.check_approval_said(words)
    assert no.value.errors[0]["field"] == "approve.said" and next_ in no.value.errors[0]["fix"]


def test_a_yes_in_a_language_that_nobody_here_knows_goes_on_with_its_meaning_in_brackets():
    words = "sawa, endelea"
    with pytest.raises(Refused) as no:
        jobs.check_approval_said(words)
    assert "(yes, do it)" in no.value.errors[0]["fix"] and "not asked again" in no.value.errors[0]["fix"]
    jobs.check_approval_said(f"{words} (yes, go on)")
    with pytest.raises(Refused):
        jobs.check_approval_said("hapana, subiri (no, wait)")


def test_long_words_are_read_quickly():
    import time
    began = time.monotonic()
    for word in ("if it ", "show me ", "nemoj ako je ", "yes, but not "):
        yes.why_not(word * 500)
    assert time.monotonic() - began < 2


def test_the_yes_that_an_account_gives_by_its_threshold_is_not_read_as_words(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    account = tools.call(ws, "account", {"action": "create", "name": "Kora", "auto_approve_under": 0.1})["account"]
    auto, _ = scope.auto_approve(ws, account, {"digest": "a" * 16, "to_pay_usd": 0.05, "rows": []}, None)
    assert auto["how"] == "auto" and yes.why_not(auto["said"]) == yes.UNKNOWN


def test_a_paid_fetch_of_an_account_takes_no_other_words_for_a_yes(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    account = tools.call(ws, "account", {"action": "create", "name": "Kora"})["account"]
    args = {"action": "scout", "account": account, "payload": {"source": "apify_tiktok", "count": 10, "query": {"search": "espresso"}}}
    digest = tools.call(ws, "account", {**args, "sub_action": "estimate"})["estimate"]["digest"]
    out = tools.call(ws, "account", {**args, "sub_action": "fetch", "approve": {"estimate": digest, "said": "show me the list first"}})
    assert not out["ok"] and out["errors"][0]["field"] == "approve.said"
