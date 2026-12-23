# -*- coding: utf-8 -*-

##############################################################################
#
# Addon: plugin.video.tube_er
# Module: helper.py
# Author: Mau!X ER
# Created on: 06.03.2026
# License: AGPL v.3 https://www.gnu.org/licenses/agpl-3.0.html
#
##############################################################################





def get_help_text():

    return """[B][COLOR orange] ----- ==== [    TUBE.ER  ::  NÁPOVĚDA K NASTAVENÍ    ] ==== ----- [/COLOR][/B]

[B][COLOR limegreen]1.  ZÍSKÁNÍ FUNKČNÍCH YOUTUBE COOKIES[/COLOR][/B]

V Chromu použij rozšíření [COLOR orange][ Get cookies.txt LOCALLY ][/COLOR], které uvádí dokumentace yt-dlp.

1. Nainstaluj rozšíření Get cookies.txt LOCALLY.
2. Na stránce chrome://extensions/ povol rozšíření v anonymním režimu.
3. Zavři případná otevřená anonymní okna a otevři nové pomocí Ctrl+Shift+N.
4. Přihlas se na YouTube svým účtem s ověřeným věkem.
5. Ve stejné záložce otevři https://www.youtube.com/robots.txt. Ostatní anonymní záložky nech zavřené.
6. Pomocí rozšíření exportuj pouze cookies domény youtube.com ve formátu Netscape.
7. Zavři anonymní okno.
8. Soubor pojmenuj cookies.txt a ulož ho na výchozí cestu TUBE.ER:
   [COLOR white]special://masterprofile/DATA--TUBE/COOKIES/cookies.txt[/COLOR]
   Pokud soubor uložíš jinam, nastav jeho cestu v TUBE.ER v položce SOUBOR COOKIES.TXT.

YouTube při běžném používání prohlížeče obnovuje přihlašovací cookies. Export v anonymním okně a jeho zavření pomáhá zabránit tomu, aby prohlížeč právě vyexportované cookies zneplatnil. Soubor obsahuje přihlašovací údaje k relaci, proto ho nesdílej.

Dokumentace yt-dlp:
https://github.com/yt-dlp/yt-dlp/wiki/Extractors#exporting-youtube-cookies


[B][COLOR limegreen]2.  HUDEBNÍ RÁDIA A NÁHODNÉ PLAYLISTY[/COLOR][/B]
Addon nabízí dvě funkce pro generování nekonečných playlistů :

• [COLOR orange]RADIO : STYLES MIX  [ STYLES / TAGS ][/COLOR] :
  Slouží k naladění jednoho konkrétního žánru ( METAL nebo NIGHTWISH ).

  [COLOR darkgrey]- Pokud zde zadáte více stylů oddělených čárkami ( ROCK, DNB, DISCO )
  - Addon to automaticky rozpozná jako váš "STYLES MIX".
  - Čárky rozdělí a při každém kliknutí náhodně vyhledá jeden ze stylů. 
  - Aby nedocházelo k chybám vyhledávače YouTube.[/COLOR]

• [COLOR orange]RADIO : SHUFFLED!  [ MUSIC POOL STYLE ][/COLOR] :
  Zde se definuje váš osobní "Zásobník" žánrů ( vždy oddělený čárkami ). 
  Tlačítko [ SHUFFLED! ] si při každém spuštění vylosuje právě jeden žánr z tohoto zásobníku.

• [COLOR orange]RADIO : NOW-PLAY[/COLOR] :
  Automaticky analyzuje právě přehrávané video ( Nebo se dotáže na Video ID )
  Vygeneruje rádio z doporučených souvisejících videí ...


[B][COLOR limegreen]3.  YT-DLP A JAVASCRIPT RUNTIMES  ( DENO / QUICKJS )[/COLOR][/B]
Proč YT-DLP potřebuje JavaScript? YouTube šifruje prémiové DASH formáty ( 1080p+ a kvalitní audio ). K jejich dešifrování je nutné na pozadí spustit kousek JS kódu.

• [COLOR orange]PROBLÉM - FLATPAK / SANDBOX[/COLOR] :
  Aplikace je v kontejneru a nemá přístup k systémovým knihovnám.
  Standardní spouštění přes systém selhává ( Permission denied ).

• [COLOR orange]ŘEŠENÍ V ADDONU[/COLOR] :
  DENO a QUICKJS-NG nainstalujte ve správci JAVASCRIPT doplňku YATS.ER.
  V TUBE.ER vyberte režim enginu. Aktivní zdroj a test spuštění ukáže Diagnostika.


[B][COLOR limegreen]4.  YT-DLP KLIENTI PRO EMULACI[/COLOR][/B]
Obcházení blokací YouTube addon umožňuje YT-DLP emulovat klienty.
Seznam podporovaných klientů ( oddělené čárkou, bez mezer ) :

• [COLOR orange]WEB[/COLOR] :
web, web_embedded, web_music, web_creator, mweb
• [COLOR orange]MOBILNÍ[/COLOR] :
android, ios, android_vr
• [COLOR orange]TV A KONZOLE[/COLOR] :
tv, tv_embedded, tv_downgraded, tv_simply
• [COLOR orange]SPECIÁLNÍ[/COLOR] :
default, all


[B][COLOR limegreen]5.  VIEW SYSTEM / LAYOUT ENGINE  ( ARCTIC FUSE 3 )[/COLOR][/B]
Seznam ID pohledů, které lze v nastavení vnutit ( Force View ID ) pro
specifické kategorie, aby Kodi ihned skočilo do správného layoutu :

• [COLOR orange]50X[/COLOR] :
Řádky / Seznamy ( Jednorozměrné pohledy )
• [COLOR orange]51X[/COLOR] :
Stěny ( Dvourozměrné mřížky )
• [COLOR orange]54X[/COLOR] :
Alternativní layout systém ( 508 pro Media Info )

[COLOR darkgrey]( Nastavení 0 je vynucování zakázáno, použije se defaultní pohled skinu )[/COLOR]


[B][COLOR limegreen]6.  ARCTIC FUSE 3 : VIEWTYPES ID[/COLOR][/B]

[COLOR orange]VIEWS :     STANDARD[/COLOR]
================
0           Square
1           Landscape
2           Poster
3           Circle
4           Board
5           Special
6           Basic
7           Media
8           Expanded  ( Media Info )
9           Flixart

[COLOR orange]VIEWS :     ADVANCED[/COLOR]
================
50X         Rows | Lists  ( one dimensional views )
51X         Walls  ( two dimensional views )
52X         Combined Control List
53X         Combined Content List
54X         Alternative layout


[COLOR orange]WIDGETS / HOME[/COLOR]
=============
300         Hub Switcher
301         Spotlight
400         Content Area
500         Widgets Area
5XX         Widget IDs
600         Switching Area
601         Switcher Control
7XX         Widget IDs supplementary
800         Sidemenu


[B][COLOR limegreen]7.  ARCTIC FUSE 3  ::  LIVE SEARCH ENDPOINT  ( AF3_SEARCH )[/COLOR][/B]
Addon obsahuje dedikovaný endpoint navržený speciálně pro bleskové vyhledávání ve skinu Arctic Fuse 3 a TMDbHelper widgetech. Neukládá hledání do historie a má integrovanou ochranu proti zahlcení API při psaní.

• [COLOR orange]URL ENDPOINT PRO WIDGETY[/COLOR] :
  [COLOR white]plugin://plugin.video.tube_er/?action=af3_search&q=$INFO[ListItem.Title][/COLOR]

• [COLOR orange]NASTAVITELNÉ PARAMETRY[/COLOR] :
  - [COLOR darkgrey]af3.search.limit : Počet vrácených výsledků.[/COLOR]
  - [COLOR darkgrey]af3.search.delay : Prodleva v ms před odesláním dotazu při psaní.[/COLOR]


[B][COLOR limegreen]8.  VOLÁNÍ A URL AKCE  ( WIDGETY / YATSE / REMOTE )[/COLOR][/B]
Tyto URL příkazy lze použít v menu, kódování skinu, Yatse dálkovém ovládání nebo v addonu Universal Remote :

• [COLOR orange]HLAVNÍ NABÍDKY[/COLOR] :
  ( Domovské menu )
  [COLOR white]plugin://plugin.video.tube_er/[/COLOR]
  ( Kanály a příspěvky )
  [COLOR white]plugin://plugin.video.tube_er/?action=feed[/COLOR]
  ( Odběry )
  [COLOR white]plugin://plugin.video.tube_er/?action=subscriptions[/COLOR]
  ( Populární videa )
  [COLOR white]plugin://plugin.video.tube_er/?action=popular[/COLOR]
  ( Trendy )
  [COLOR white]plugin://plugin.video.tube_er/?action=trending[/COLOR]
  ( Hudební trendy )
  [COLOR white]plugin://plugin.video.tube_er/?action=trending&type=music[/COLOR]
  ( Herní trendy )
  [COLOR white]plugin://plugin.video.tube_er/?action=trending&type=gaming[/COLOR]
  ( Filmové trendy )
  [COLOR white]plugin://plugin.video.tube_er/?action=trending&type=movies[/COLOR]
  ( Historie sledování )
  [COLOR white]plugin://plugin.video.tube_er/?action=watch_history[/COLOR]
  ( Mé playlisty ) 
  [COLOR white]plugin://plugin.video.tube_er/?action=user_playlists[/COLOR]
  ( Oblíbená videa )
  [COLOR white]plugin://plugin.video.tube_er/?action=liked_playlist[/COLOR]

• [COLOR orange]PLAYLISTY A RÁDIA[/COLOR] :
  ( Zobrazit obsah playlistu )
  [COLOR white]plugin://plugin.video.tube_er/?action=playlist&playlistId={ID}[/COLOR]
  ( Přehrát playlist )
  [COLOR white]plugin://plugin.video.tube_er/?action=play_playlist&playlistId={ID}&shuffle=false[/COLOR]
  ( Přehrát náhodně )
  [COLOR white]plugin://plugin.video.tube_er/?action=play_playlist&playlistId={ID}&shuffle=true[/COLOR]
  ( Spustit Rádio ze stylů )
  [COLOR white]plugin://plugin.video.tube_er/?action=gen_playlist&mode=settings[/COLOR]
  ( Spustit Rádio ze zásobníku )
  [COLOR white]plugin://plugin.video.tube_er/?action=radio_from_video[/COLOR]  ( Rádio podle videa )

• [COLOR orange]VYHLEDÁVÁNÍ A PŘEHRÁVÁNÍ[/COLOR] :
  ( Menu hledání )
  [COLOR white]plugin://plugin.video.tube_er/?action=search[/COLOR]
  ( Vyhledat výraz )
  [COLOR white]plugin://plugin.video.tube_er/?action=search&q={DOTAZ}[/COLOR]
  ( Bleskové live hledání )
  [COLOR white]plugin://plugin.video.tube_er/?action=af3_search&q={DOTAZ}[/COLOR]
  ( Přehrát video ID )
  [COLOR white]plugin://plugin.video.tube_er/?action=play&videoId={VIDEO_ID}[/COLOR]
  ( Otevřít nastavení )
  [COLOR white]plugin://plugin.video.tube_er/?action=settings[/COLOR]


[B][COLOR limegreen]9.  PŘÍKAZY RUNSCRIPT  ( KLÁVESOVÉ ZKRATKY A SKRIPTY )[/COLOR][/B]
Příkazy pro spouštění akcí přes Kodi JSON-RPC nebo klávesové zkratky :

• [COLOR orange]SPRÁVA OBLÍBENÝCH A KANÁLŮ[/COLOR] :
  ( Lajkovat právě přehrávané video )
  [COLOR white]RunScript(plugin.video.tube_er,likeCurrentVideo)[/COLOR]
  ( Uložit právě přehrávanou skladbu do playlistu )
  [COLOR white]RunScript(plugin.video.tube_er,saveCurrentVideo)[/COLOR]
  ( Lajkovat konkrétní video )
  [COLOR white]RunScript(plugin.video.tube_er,likeVideo,{VIDEO_ID})[/COLOR]
  ( Přidat video do playlistu )
  [COLOR white]RunScript(plugin.video.tube_er,addVideoToPlaylistDialog,{VIDEO_ID})[/COLOR]
  ( Přidat kanál do feedu )
  [COLOR white]RunScript(plugin.video.tube_er,removeChannelFromFeed,{CHANNEL_ID})[/COLOR]

• [COLOR orange]EXTERNÍ PŘEHRÁVÁNÍ A DIAGNOSTIKA[/COLOR] :
  ( Přehrát v YT-DLP )
  [COLOR white]RunScript(plugin.video.tube_er,playFromYouTube,{VIDEO_ID})[/COLOR]
  ( Přehrát v YouTube addonu )
  [COLOR white]RunScript(plugin.video.tube_er,playWithYouTube,{VIDEO_ID})[/COLOR]
  ( Spustit hloubkovou diagnostiku )
  [COLOR white]RunScript(plugin.video.tube_er,checkRuntimes)[/COLOR]
  ( Vymazat cache paměť )
  [COLOR white]RunScript(plugin.video.tube_er,clearCache)[/COLOR]
  ( Vymazat historii vyhledávání )
  [COLOR white]RunScript(plugin.video.tube_er,clearHistory)[/COLOR]
  ( Vybrat Invidious server )
  [COLOR white]RunScript(plugin.video.tube_er,selectInstance)[/COLOR]  


[B][COLOR orange] ------- =====    [    HELP ENDING  :  FUCK OFF    ]    ===== ------- [/COLOR][/B]
"""
