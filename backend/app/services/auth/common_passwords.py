"""Самые распространённые пароли для проверки при создании и смене пароля (services/auth/passwords.validate_password_strength).

Источник — список «10k-most-common» из SecLists (https://github.com/danielmiessler/SecLists, лицензия MIT), 10 000 самых частых
паролей. Оставлены только те, которые проходят остальные правила стойкости (не короче 8 символов, есть и буква, и цифра): более
короткие и состоящие из одних букв или цифр отклоняются раньше и в словаре не нужны. Значения приведены к нижнему регистру —
проверка сравнивает пароль после casefold(), поэтому «Password1» и «PASSWORD1» отклоняются так же, как «password1».

Словарь в модуле, а не в текстовом файле: он попадает и в образ Docker, и в сборку PyInstaller без отдельных записей о данных.
Менять набор можно только вместе с тестом test_review_2166_common_passwords.py (он следит за нормализацией записей)."""

from __future__ import annotations

_RAW = """
063dyjuy 085tzzqi 1234abcd 1234qwer 12locked 12qwaszx 151nxjmt 154ugeiu 1a2b3c4d 1letmein 1michael 1million 1passwor
1q2w3e4r 1q2w3e4r5t 1qaz2wsx 1qazxsw2 1x2zkg8w 201jedlz 20spanks 23skidoo 368ejhih 380zliki 383pdjvl 474jdvff 50spanks
551scasi 554uzpad 55bgates 5wr2i7h8 69camaro 766rglqy 863abgsg 8j4ye3uz 911turbo a1234567 a1b2c3d4 aaaaaaa1 abc12345
abcd1234 abcdefg1 access14 access99 allison1 alpha123 america1 andyod22 anthony1 anthony7 apollo13 apple123 arizona1
arsenal1 asdf1234 asshole1 austin31 b929ezzh babylon5 basebal1 baseball1 beatles1 bigdick1 birthday1 birthday4
blink182 blue1234 brandon1 broncos1 bubba123 bubbles1 buddy123 buffalo1 bulldog1 cameron1 captain1 care1839 cartman1
cbr900rr cezer121 charles1 charlie1 charlie123 charlie2 chelsea1 chester1 chicago1 chicken1 chris123 claudia1 corvet07
cowboys1 cricket1 crystal1 csfbr5yy cygnusx1 dad2ownu dapzu455 death666 destiny1 devil666 diamond1 digital1 dilbert1
dodgers1 dolphin1 dragon12 dragon69 dreamer1 drummer1 eclipse1 england1 express1 f00tball fatluvr69 favorite2
favorite6 ferrari1 ffvdj474 fishing1 florida1 flyers88 football1 fordf150 formula1 fortune12 frankie1 freedom1
front242 fuckoff1 fuckyou1 fuckyou2 gabriel1 gandalf1 gateway1 gateway2 general1 genesis1 gfxqx686 gizmodo1 gnasher23
gordon24 green123 gregory1 gsxr1000 happy123 hawaii50 heather1 hello123 hihje863 hooters1 hotmail0 hotmail1 houston1
huskers1 hzze929b iloveyou1 iloveyou2 iqzzt580 isacs155 iverson3 jackass1 jackson1 jackson5 james007 jasmine1 jessica1
jo9k2jw2 johnson1 jordan23 jupiter1 jupiter2 just4fun kcj9wx5n kordell1 kristin1 letmein1 letmein2 letmein22 lincoln1
luv2epus madison1 marcius2 marines1 marino13 mash4077 master12 matthew1 maxwell1 mazda626 mazdarx7 melanie1 melissa1
mercury1 michael1 michael2 misfit99 money123 monkey12 monster1 montana1 mounta1n mustang1 mustang2 mustang5 mustang6
mwq6qlzo myspace1 nancy123 nascar24 natalie1 natasha1 ncc1701a ncc1701d ncc1701e ncc74656 nemrac58 newpass6 newyork1
nirvana1 nwo4life ozlq6qwm pa55w0rd pa55word packers1 paladin1 pantera1 panther1 pass1234 passw0rd passwor1 password1
password2 password9 patches1 patrick1 peaches1 penguin1 perfect1 phantom1 phoenix1 playboy1 playboy2 pool6123
porn4life porsche1 porsche9 postov1000 prelude1 primetime21 private1 ptfe3xxp pumpkin1 pussy123 pussy4me pxx3eftp
q1w2e3r4 qcmfd454 quant4307s qwer1234 qwert123 qwerty12 qwerty123 r2d2c3po raiders1 rainbow1 rainbow6 rangers1
rasta220 rebecca1 richard1 rt6ytere rush2112 russell1 sabrina1 samsung1 sanity72 satan666 save13tx scooter1 scorpio1
shadow12 shannon1 skeeter1 skipper1 slimed123 soccer10 soccer11 soccer12 sooners1 spartan1 special1 spencer1 ssptx452
stanley1 stephen1 stewart1 success1 summer69 summer99 test1234 testing1 therock1 thumper1 thunder1 tiffany1 tiger123
tmjxn151 trinity1 trooper1 trouble1 trumpet1 trustno1 turkey50 vampire1 vanessa1 vikings1 vincent1 voyager1 warrior1
welcome1 wg8e3wjf william1 windows1 winston1 winter99 wp2003wp wrinkle1 wrinkle5 xxxxxxx1 yamahar1 yankees1 yankees2
year2005 yqlgr667 yvtte545 yy5rbfsc zachary1 zaq12wsx zaq1xsw2 zxcvbnm1
"""

COMMON_PASSWORDS: frozenset[str] = frozenset(_RAW.split())
