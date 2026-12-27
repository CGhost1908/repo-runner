"""Duzeltme evresi kapanis tablosu (Madde 9): salt-okuma, yalniz stdout.

Girdiler: results.jsonl, queue.txt, leftovers.md ve evre basi commit'i (--base, varsayilan 363ce7c).
Hicbir dosyaya yazmaz; ag ve surec kullanmaz. Tek dis cagri `git show` / `git log` / `git rev-list` (salt-okuma, `git()`).

Evre basi kumesi (d190a82'deki yontem): --base commit'indeki results.jsonl'in son kayitlari, o commit'in
ONCEKI surumundeki (<base>^) classify.py ile bellekte siniflandirilir; son durumu `arac_siniri` kalan repolar
kumeyi olusturur (d190a82'de 129). Not: <base> icindeki classify.py (Fix #170 alt siniflari) ayni kayitlarda
110 verir; 129 yalniz alt siniflar yokken ("start_other" tek torba) tutar. --classify-ref ile degistirilebilir.

Her repo icin "simdi" durumu guncel classify.py ile log_tail'den yeniden turetilir (report.load).
Insansiz basari orani report.py ile ayni formulle (summary/pct/superclass) hesaplanir.

--backend-started <ISO zaman> (istege bagli): kural->repo tablosuna "kural etkin miydi" sutunu ekler.
  evet = repo kaydinin zamani kural commit'inden sonra VE backend commit'ten sonra baslamis;
  hayir = diger durumlar (kayit commit'ten once ya da backend eski kodla calisiyordu);
  kayit yok = repo icin hic kayit yok. Zamansiz ISO degeri yerel saat sayilir. Verilmezse cikti degismez.

--closing (istege bagli): Madde 9 kapanis ciktisi. Evre basi kumesindeki her repo YALNIZ BIR kategoriye girer
  (oncelik closing_category docstring'inde), repo tablosu + insansiz oran ile evre basi 56.2% (162/288) karsilastirmasi
  yalniz stdout'a yazilir; mevcut cikti yerine gecer, hicbir dosya degismez.

Kullanim: uv run python -m tools.trials.phase_table [--base 363ce7c] [--classify-ref 363ce7c^]
          [--backend-started 2026-12-22T03:54:01+03:00] [--closing]
"""
import argparse
import json
import re
import subprocess
import sys
import types
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.trials import report  # noqa: E402
from tools.trials import classify as classify_now  # noqa: E402
from tools.trials.loop import counted_superclass  # noqa: E402
from tools.trials.loop import stage_of  # noqa: E402

DATA = ROOT / "docs" / "trial-runs"
RESULTS_REL = "docs/trial-runs/results.jsonl"
CLASSIFY_REL = "tools/trials/classify.py"

OUTCOMES = ["çözüldü", "ilerledi", "kapsam dışına alındı", "insan girdisi", "leftovers.md'de", "hâlâ açık",
            "henüz yeniden denenmedi"]
# --closing kategorileri (her repo yalniz birinde) ve evre basi insansiz oran (d190a82: 56.2% = 162/288).
CLOSING = ["çözüldü", "ilerledi", "kapsam dışına alındı", "insan girdisi", "leftovers", "kuyrukta", "hâlâ açık"]
BASELINE_RATE = {"pct": "56.2%", "success": 162, "auto": 288}
OUT_OF_SCOPE_CLASSES = {"cli_not_server"}
OUT_OF_SCOPE_FRAMEWORKS = {"library", "cli"}

# Kural -> repolar (Fix numarasi, commit oneki, repolar). Commit hash'i git log ile cozulur.
RULES: list[tuple[str, str, list[str]]] = [
    ("#171", "9ad7015", ["itsDNNS/docsight", "maile456/GPT-team-manager"]),
    ("#172", "e9e4525", ["huangkaoya/ts-redalert2"]),
    ("#175", "e6357c8", ["All-Rated-Extreme-Demon-List/aredl-backend-v2", "mCaptcha/mCaptcha"]),
    ("#185", "f39f17a", ["entur/anshar", "geoserver/geoserver-cloud"]),
    # #186: 3184048 gövdesindeki kanıt repoları (101249b taraması aynı dört repoyu aday gösterdi).
    ("#186", "3184048", ["Authkestra/authkestra", "rim-platform/rim-server", "rari-build/rari",
                         "hrishikeshdkakkad/fluidbox"]),
    # #187-#192: docs/repo-trials/2026-12-22.md "Yeniden kuyruğa alınanlar" / kuyruğa eklenen repolar.
    ("#187", "fca6aa1", ["joke/spring-factory", "joinfaces/joinfaces", "kromatv/kroma",
                         "letsrevel/revel-backend", "lobsters/lobsters",
                         "liberusoftware/project-real-estate-laravel-php-filament", "liaotxcn/Weave"]),
    ("#188", "02863d4", ["metaflop/metaflop-www", "myokoym/aozorasearch"]),
    ("#189", "185841c", ["openwaka/openwaka", "opennavo/OpenNavo", "analogjs/analog"]),
    ("#192", "c3a2e8e", ["rari-build/rari", "qarax/qarax"]),
    ("#194", "a1a6325", ["scalatra/scalatra", "CoelacanthusHex/blog", "DanielSarmiento04/kairos-rs"]),
    ("#195", "1e85954", ["otusoa/lism-ui-vue", "sveltekit-i18n/lib", "vivliostyle/vivliostyle-cli"]),
    ("#196", "f01b3ac", ["xichan96/dinotty", "MateoCerquetella/agentum"]),
    ("#197", "3d97222", ["entur/anshar", "geoserver/geoserver-cloud"]),
    ("#198", "41ae84a", ["Authkestra/authkestra", "actix/actix-extras"]),
    ("#207", "0211c36", ["OpenDominion/OpenDominion", "RetroAchievements/RAWeb"]),
    ("#209", "baf6da4", ["jgthms/css-reference", "jgthms/html-reference"]),
    ("#210", "02166f5", ["RetroAchievements/RAWeb", "liberusoftware/project-real-estate-laravel-php-filament"]),
    # #214-#215: docs/repo-trials/2026-12-23.md "Madde 3a: eksik üretilmiş dosya" (Prisma istemcisi; Nuxt modül hazırlığı).
    ("#214", "1272bf3", ["palavido-dev/gratis-gis", "Nerimity/nerimity-server"]),
    ("#215", "c5b4e5f", ["nuxt-modules/mcp-toolkit", "besidka/besidka"]),
    # #216-#219: docs/repo-trials/2026-12-23.md "Madde 3b: kalan üretilmiş dosya kümeleri".
    ("#216", "fa5240d", ["ppxb/miyabi"]),
    ("#217", "376328e", ["roshan-raj/Alumni-Connect"]),
    ("#218", "00d4f53", ["Nerimity/nerimity-server"]),
    ("#219", "a533845", ["sh1nj1/collavre"]),
    # #220-#221: docs/repo-trials/2026-12-23.md "Madde 4a: Hugo ve JDK sürümü" (resmi Hugo imajı; JDK pom taraması).
    ("#220", "f4eb706", ["rladies/rladiesguide"]),
    ("#221", "0fcccf3", ["geoserver/geoserver-cloud"]),
    # #222-#224: docs/repo-trials/2026-12-23.md "Madde 4b: Ruby/.NET/Node/Go sürümü" (Go: aday yok).
    ("#222", "2f7b955", ["seuros/jsonrpc-rails"]),
    ("#223", "f60754f", ["avenvail/avenvail"]),
    ("#224", "410b4f2", ["iloveitaly/python-starter-template"]),
    # #225-#229: docs/repo-trials/2026-12-23.md "Madde 5: Windows'a özgü hatalar" (günlük imzası -> tek konteyner denemesi).
    ("#225", "50989fe", ["analogjs/analog", "opennavo/OpenNavo"]),
    ("#226", "c6f19cb", ["openwaka/openwaka", "cloudcmd/deepword"]),
    ("#227", "d5523ad", ["kromatv/kroma"]),
    ("#228", "b30c081", ["next-moe/nextmoe-infra"]),
    ("#229", "f4b9c4f", ["pretalx/pretalx"]),
    # #230-#233: docs/repo-trials/2026-12-23.md "Madde 6: adres/port ve sağlık" (yavaş ilk yanıt, Go literal portu, Rust bind env, loopback yönlendirme).
    ("#230", "9a6c104", ["statamic/statamic", "reviactyl/panel", "liberusoftware/project-real-estate-laravel-php-filament"]),
    ("#231", "5f9f12f", ["uozi-tech/cosy"]),
    ("#232", "f083d4b", ["aiwatchdogsindia/aiwatchdogs.in"]),
    ("#233", "876e01b", ["xichan96/dinotty", "MateoCerquetella/agentum"]),
    # #234-#239: docs/repo-trials/2026-12-23.md "Madde 7: yan servis ve göç" (yerel imaj eşlemesi, compose ${VAR}, varsayılan port, uygulama env'i, Rails db:prepare, Laravel anahtar+migrate).
    ("#234", "2bdac46", ["RetroAchievements/RAWeb"]),
    ("#235", "25bee68", ["All-Rated-Extreme-Demon-List/aredl-backend-v2", "OpenDominion/OpenDominion", "liaotxcn/Weave"]),
    ("#236", "8c07c41", ["usetrmnl/kuroshiro"]),
    ("#237", "28405ec", ["lylo/pagecord"]),
    ("#238", "3275526", ["openSUSE/osem", "OregonDigital/OD2", "ElixirTeSS/TeSS"]),
    ("#239", "3aa0b49", ["OpenDominion/OpenDominion"]),
    # #240-#244: docs/repo-trials/2026-12-23.md "Madde 8: sunucusu olmayanlar" (Dockerfile'sız sunucu sinyali, gemspec, Gradle eklentisi, echo/CSS-derleyici betiği, alt paket).
    ("#240", "d544b17", ["crazy-max/echo-ipfilter", "vivliostyle/vivliostyle-cli"]),
    ("#241", "dc61d48", ["Betterment/webvalve"]),
    ("#242", "6863493", ["joke/spring-factory"]),
    ("#243", "4e3223a", ["jgthms/css-reference", "jgthms/html-reference", "una-ui/una-ui"]),
    ("#244", "e70c014", ["una-ui/una-ui", "vivliostyle/vivliostyle-cli"]),
    # #245-#248: docs/repo-trials/2026-12-23.md "Madde 9a: gruplanmamış repolar" (Pipfile bağımlılığı, amaca özgü requirements dosyası, Node >= 25 corepack, ilgisiz .gitignore olumsuzlaması).
    ("#245", "04311b7", ["rodlukas/UP-admin"]),
    ("#246", "9ff79e5", ["marcelo-earth/generative-manim"]),
    ("#247", "906d54f", ["iloveitaly/python-starter-template"]),
    ("#248", "518449b", ["sh1nj1/collavre"]),
    # #249-#251: docs/repo-trials/2026-12-23.md "Madde 9b" (workspace alt paketi .env, Java derlemesinde npm/node, Hugo modül Min sürümü).
    ("#249", "79e6e78", ["plotwist-app/plotwist"]),
    ("#250", "9bcf3e1", ["cezarykluczynski/stapi"]),
    ("#251", "875a024", ["zetxek/adrianmoreno.info"]),
    # #252-#257: docs/repo-trials/2026-12-23.md "Madde 9c" (Rails postgres unix soketi, kendi paketini içe aktaran oyun alanı, log dizini, ruby ffi sistem kütüphanesi, Next tek seferlik öneri, Composer kütüphanesi).
    ("#252", "0ef0c24", ["ossf/best-practices-badge"]),
    ("#253", "62e3544", ["nuxt-content/nuxt-llms"]),
    ("#254", "293dc83", ["kanishka-linux/reminiscence"]),
    ("#255", "a51d73f", ["manyfold3d/manyfold"]),
    ("#256", "f2ca283", ["RINOHeinrich1/onir-cms"]),
    ("#257", "9ee1f15", ["jeffersongoncalves/filament-matomo"]),
    # #258-#261: docs/repo-trials/2026-12-23.md "Madde 9d" (konteyner yeniden deneme sağlık bütçesi, etkileşimli playground seçici, içe aktarılan kardeş paketin hazırlığı, @nuxt/content v3 better-sqlite3).
    ("#258", "74cd3e4", ["cloudcmd/deepword", "kromatv/kroma", "openwaka/openwaka", "pretalx/pretalx"]),
    ("#259", "8fa379b", ["Hikarinagi/web"]),
    ("#260", "c7895f3", ["vitejs/devtools"]),
    ("#261", "9202a5a", ["oekazuma/svelte-meta-tags"]),
    # #262-#265: docs/repo-trials/2026-12-23.md "Madde 9e" (betikteki literal port, rust-embed ön yüz paketi, var olan Flask modülü, eklenti çıktısı dizini).
    ("#262", "56de32e", ["BlackShoreTech/gittok.dev"]),
    ("#263", "906ad17", ["xichan96/dinotty"]),
    ("#264", "1a0ecc2", ["ChurtLabs/FlintTrade"]),
    ("#265", "0a282e6", ["endoflife-date/endoflife.date"]),
    # #266: Madde 9e (e), gitignore'lu wrangler yapılandırması şablondan kopyalanır (kurulumdan önce).
    ("#266", "3a6d12d", ["foxlau/react-router-better-auth"]),
    # #267-#270: docs/repo-trials/2026-12-23.md "Madde 10a" (Laravel eksik SQLite dosyası, Go çalışma zamanına bağlı paket için go.mod imajı, Nx project.json serve portu, Rails database.yml şablonu ve dummy göçü); her kuralda bir başarılı regresyon reposu.
    ("#267", "447b051", ["liberusoftware/project-real-estate-laravel-php-filament", "durable-workflow/waterline"]),
    ("#268", "f4ab476", ["go-eagle/eagle", "snowmerak/dbsc-go"]),
    ("#269", "842c2c1", ["analogjs/analog"]),
    ("#270", "4731182", ["lobsters/lobsters", "AlchemyCMS/alchemy_cms", "ilkertoklu/rokapi"]),
    # #271-#274: docs/repo-trials/2026-12-23.md "Madde 10b" (test profilli compose servisi, MySQL kök parolası config dosyasından, Laravel LOG_CHANNEL=stderr); #273 denendi ve geri alındı (kural yok); her kuralda bir başarılı regresyon reposu.
    ("#271", "52c5a6a", ["ElixirTeSS/TeSS", "archtechx/tenancy"]),
    ("#272", "f9fc0d4", ["liaotxcn/Weave", "boxwise/boxtribute"]),
    ("#274", "551180a", ["statamic/statamic", "reviactyl/panel", "durable-workflow/waterline"]),
    # #275-#278 (Madde 10b, devam): kök üye alt paket taraması; Gradle ProcessBuilder ile npm; (A || echo) && B zinciri; canlı süreçte logs/ dizini.
    ("#275", "a1a5a9f", ["nuxt-hub/core"]),
    ("#276", "b36c081", ["cezarykluczynski/stapi", "bassages/home-server"]),
    ("#277", "bc03b34", ["nuxt-content/nuxt-llms", "filipsobol/sonda"]),
    ("#278", "1203b18", ["kanishka-linux/reminiscence", "activist-org/activist"]),
    # #279 (Madde 10c): web-application-type=none Spring Boot uygulamasında dinleme portu application.properties literali (Maven'da başarılı repo yok; Gradle başarılısı yalnız dokunulmadığını doğrular). #271, #272, #274 10b'de yazılmıştı.
    ("#279", "211bde0", ["entur/anshar", "bassages/home-server"]),
    # #280 (Madde 10d): dongu siniri konteyner baslangicindan itibaren urunun saglik butcesinden hesaplanir (tools/trials/loop.py, urun degil; dongu yeniden baslayinca etkin).
    ("#280", "7b6f3a9", ["kromatv/kroma", "openwaka/openwaka", "pretalx/pretalx"]),
    # #281 (Madde 10e): vite'in varsayilan acik yerel HTTPS eklentisi (mkcert/basic-ssl) projenin kendi kapatma degiskeniyle kapatilir; foxlau vite'li ama kapatma yolu yok (komut ayni).
    ("#281", "21d0416", ["BlackShoreTech/gittok.dev", "foxlau/react-router-better-auth"]),
    # #282 (Madde 10f): kokte compose yok, tek kok disi dev compose (deploy/docker altinda) db servisi tanimliyorsa sidecar kurulur, DATABASE_URL host/portu yeniden yazilir; hrishikeshdkakkad/fluidbox canli dongude denenecek.
    ("#282", "7118be7", ["hrishikeshdkakkad/fluidbox", "steponeerror/ip-radar"]),
    # #283 (Madde 10f): derleme gunlugunde Go runtime ic yapisi imzasi varsa go.mod surumune uyan golang:1.X ile tek yeniden deneme (polyglot.py; routes.py baglantisi #284 ile yapildi).
    ("#283", "8d68745", ["go-eagle/eagle", "uozi-tech/cosy"]),
    # #284 (Madde 10g): #283 kurali routes.py tek konteyner hata yoluna baglandi (_try_go_runtime_retry); imzali gunlukte tek golang:1.X denemesi canli dongude etkin, imzasizda davranis ayni.
    ("#284", "6146ff3", ["go-eagle/eagle", "uozi-tech/cosy"]),
    # #285 (Madde 10h): CACHE_STORE=database ama `cache` tablosunu kuran migration yok -> migrate ve sunucu CACHE_STORE=array ile calisir (polyglot.laravel_cache_env); #267 devredeydi, migrate permission_tables adiminda dustu.
    ("#285", "9eb82bb", ["liberusoftware/project-real-estate-laravel-php-filament"]),
    # #286 (Madde 10i): Angular dalinin `npm start -- --host .. --port N` komutu #269 Nx serve portu kuralini kaciriyordu; ek bayrakli komut da Nx varsayilan projenin serve portunu alir. Basarili regresyon reposu yok (kuyrukta Angular/Nx basarili kayit bulunmuyor).
    ("#286", "655d72c", ["analogjs/analog"]),
    # #287 (Madde 10i): `config file not found` panigi + config/ kokunde dosya yok + tek config/{local,dev,development} dizini + kaynak APP_ENV okuyor -> tek yeniden deneme -e APP_ENV=<dizin> (polyglot.plan_go_app_env_retry).
    ("#287", "51e2514", ["go-eagle/eagle", "ciliverse/cilikube"]),
    # #288 (Madde 10j): Rack/Sinatra (Rails degil) kaynakta Redis.new / Dalli::Client.new kuruyor, Gemfile gem'i bildiriyor, loopback disi sabit adres yok, compose yok -> pod'a redis:7-alpine / memcached:1.6-alpine yan servisi (rack_kv_sidecar.py). Rails ve compose'lu projelerde davranis ayni.
    ("#288", "2b3a1c5", ["pipes-digital/pipes", "epistrephein/rubies"]),
    # #289 (Madde 10j): Rails motorunda (bin/rails APP_PATH dummy) `rails db:prepare` tanimsiz (Unrecognized command); dummy db `db:migrate` ile hazirlanir (polyglot.RAILS_ENGINE_DB_MIGRATE). Duz Rails uygulamasi db:prepare ile aynen devam eder.
    ("#289", "7ed9f45", ["AlchemyCMS/alchemy_cms"]),
    # #290 (Madde 10j): Django runserver ayakta + `unapplied migration(s)` + `sqlite3 no such table` (HTTP 500) imzasi -> sunucu durdurulur, `manage.py migrate --noinput` bir kez, ayni komutla tek yeniden deneme (django_migrate_retry.py, routes.py). SQLite disi hatalar imzayi uretmez.
    ("#290", "d312aa8", ["juntagrico/juntagrico"]),
    # #291 (Madde 10k): compose db servisi `pgvector/pgvector` (postgres imaji) hicbir INFRA_KEYWORD ile eslesmiyordu, db yan servisi baslatilmiyordu; artik postgres sayilir (port 5432, yerel trust varsayilani). Duz postgres/redis ve pgvector yonetim arayuzu imajlari ayni.
    ("#291", "542b8f9", ["Abolfazlrwm/docubot"]),
    # #292 (Madde 10k): yerel (docker disi) uygulamanin .env baglanti anahtari (POSTGRES_HOST, REDIS_URL, DATABASE_URL) host olarak baslatilan yan servis adini (`db`, `redis`) tasiyorsa komuta KEY=127.0.0.1 eklenir; yalniz tam servis adi eslesir, port ve kimlik bilgisi degismez, docker uygulamasi pod yolunu kullanir.
    ("#292", "913c86b", ["Abolfazlrwm/docubot"]),
    # #293 (Madde 10l): Rust kaynagi bind adresini clap yerine `std::env::var("X_BIND|HOST|ADDR")` ile okuyup loopback varsayilanina dusuyorsa konteynere X=0.0.0.0, ana makine yayimi 127.0.0.1 (polyglot._rust_bind_env). dinotty token sarti (is_loopback + DINOTTY_TOKEN, exit 2) nedeniyle KAPSAM DISI: sir uydurulmaz, #233 socat yolu surer.
    ("#293", "18bdced", ["xichan96/dinotty"]),
    # #294 (Madde 10l): Ruby kaynakta varsayilansiz `ENV.fetch('APP_HOST')` (APP|SITE|WEB|BASE|PUBLIC|SERVER|DEFAULT + HOST|HOSTNAME|DOMAIN) ve .env* tanimsizsa konteynere X=localhost (local_host_env.py). API anahtari/parola/DB_HOST ve varsayilanli fetch dokunulmaz.
    ("#294", "8dabde8", ["vol1ura/Sat_9am_5km"]),
    # #295 (Madde 10l): config dosyasindaki go-sql-driver DSN `root:PASS@tcp(local:3306)/db` (mysql/database/db.dsn, configs/config.yaml dahil) MySQL yan servisinin root parolasini belirler; bos parola = MYSQL_ALLOW_EMPTY_PASSWORD (sidecars.config_root_login). Baska kullanici, uzak host/port compose parolasini korur. moneygun (Rails 8 coklu-DB) icin kod gerekmedi: #252 yolu yeterli, test b5f19e1.
    ("#295", "46c019b", ["hhandhuan/ku-bbs"]),
    # #296 (Madde 10m): `php artisan serve` birakmaya .env varken izinli olmayan ortam degiskenlerini temizler; docker komutu `serve --no-reload` kullanir (`serve --help` listeliyorsa), -e LOG_CHANNEL/CACHE_STORE istek surecine ulasir. Ana makine komutu ayni.
    ("#296", "b0e19ba", ["statamic/statamic", "reviactyl/panel"]),
    # #297 (Madde 10m): APP_KEY dosyada bossa `key:generate --force` calisma zamani grep korumasi olmadan eklenir; dolu anahtar adimi hic eklemez, anahtar uydurulmaz. Kok neden: MissingAppKeyException (statamic, panel).
    ("#297", "4dde2e7", ["statamic/statamic", "reviactyl/panel"]),
    # #298 (Madde 10m): Java build dosyasi siniri (400) asiliyorsa kokten en yakin dosyalar once taranir (polyglot._java_version); alfabetik derin alt modul src/pom.xml'i tuketiyordu.
    ("#298", "25f9ca8", ["geoserver/geoserver-cloud"]),
    # #299 (Madde 10m): sabitlenmemis pip yedeginde dagitima bagli paketler (python-apt, dbus-python, distro-info, pygobject...) atlanir; Ubuntu `pip freeze` requirements.txt'si derlemede takiliyordu.
    ("#299", "6c868ad", ["exa-studio/ApiVault"]),
    # #300 (Madde 10n): README'de yalniz bilgi bayragi (`bin --version`, -V, --help, -h) alt komut sayilmaz, tek-seferlik cagridir; ilk satir diye secilip exit 0 ile sunucu baslamiyordu (readme_args._subcmd_rank).
    ("#300", "f361ee3", ["rim-platform/rim-server"]),
    # #301 (Madde 10n): Cargo.lock'ta prost-build var ve protoc getiren crate yoksa Docker onlugu protobuf-compiler + libprotobuf-dev kurar (polyglot._rust_needs_protoc); kok neden `Could not find protoc` build script hatasi.
    ("#301", "5b8c3e0", ["qarax/qarax"]),
    # #302 (Madde 10n): Django ayarlari PostgreSQL motorunu sabit yazmis, HOST loopback, USER/PASSWORD/NAME sabit varsayilanli ve compose postgres yoksa ayni degerlerle postgres yan servisi (django_pg_sidecar, sidecars.infra_services).
    ("#302", "24ed164", ["openstax/openstax-cms"]),
    # #303 (Madde 10o): kok package.json web uygulama catisi (SvelteKit/Vite/Nuxt/Astro/Remix) + dev/start betigi tasiyorsa ve eklenti araci yoksa alt klasordeki manifest.json eklenti sayilmaz (detector._root_is_web_app).
    ("#303", "0f67671", ["paoloviviani/Cerea"]),
    # #304 (Madde 10o): yeniden denemede pod kurulmadan once onceki denemenin kaydi temizlenir (process_runner.release_previous); eski temizlik yeni pod'u siliyordu, `No such container: rr_pod_<ad>`.
    ("#304", "d99c320", ["go-eagle/eagle"]),
    # #305 (Madde 10o): php eklenti kurulumu yapiliyorsa .env/.env.example DB_CONNECTION mysql/mariadb -> pdo_mysql, pgsql -> pdo_pgsql listeye eklenir (polyglot._php_db_driver_ext); kok neden `could not find driver`.
    ("#305", "6f5c726", ["RetroAchievements/RAWeb"]),
    # #306 (Madde 10o): Gradle/Maven dosyasinda acikca adi gecen, node_modules'suz npm alt dizininde (install* betigi ya da lockfile varsa) derlemeden once `npm ci` / `npm install` (polyglot._java_npm_install_dirs); kok neden npm run build-prod exit 127.
    ("#306", "380951c", ["cezarykluczynski/stapi"]),
    # #307 (Madde 10p): betik (en cok 3 `<pm> run` derinligi) uygulamaya ozgu tek `${X_PORT:-N}` okuyorsa (wait-on tcp:${X_PORT:-N}; PORT/harici servis adlari haric) arac portu X_PORT'a da verilir (yerel on-ek + konteyner -e; node_port_var); kok neden arka uc 3000'de acildi, saglik 8301'de bos.
    ("#307", "1512100", ["usetrmnl/kuroshiro"]),
    # #308 (Madde 10p): konteyner uygulamasi log'da tek bir `http(s)://0.0.0.0:P` dinleme adresi bildiriyor ve P yayimlanan konteyner portu degilse `-p H:P -e PORT=P` ile TEK yeniden deneme; https portu ana makine karsiligiyla #172 saglik yoluna iletilir, ana makine yalniz 127.0.0.1 (container_web_port_retry); kok neden -p 8308:80 iken uygulama :443.
    ("#308", "10d330d", ["Shmakov/Honeypot"]),
    # #309 (Madde 10p): kok tsconfig var olmayan `.nuxt/tsconfig*.json`a extend ediyorsa `dev:prepare` (ya da icinde nuxi/nuxt prepare olan `prepare`) dev'den once calisir (#253 genislemesi, node_selfimport.tsconfig_prepare_script); kok neden TSCONFIG_ERROR 500.
    ("#309", "a22fa43", ["itpropro/nuxt-oidc-auth"]),
    # #310 (Madde 10q): Hugo gunlugunde bilinen kaldirilmis/sonradan eklenmis ozellik imzasi (`no such template "_internal/google_analytics_async.html"` -> 0.124.1, `can't evaluate field Locale in type *langs.Language` -> 0.158.0; tek sabit tablo hugo_removed_feature.SIGNATURE_VERSIONS) varsa, bildirilmis surum yoksa, ozelligin surumunun imajinda tek yeniden deneme.
    ("#310", "913ce2b", ["coredns/coredns.io", "bit-orbit/the-secret-bit", "GuerillaStudio/now-playing"]),
    # #311 (Madde 10r): konteynerdeki .NET servisleri ayni ProjectReference'i (cozumlenmis ortak proje) paylasiyorsa ayni bagli klasorde esanli derleme yarisi; her servis once SIRAYLA konteynerde `dotnet build`, sonra `dotnet run --no-build` (dotnet_docker.shares_project_reference). Ortak referanssiz/tek servisli komutlar ayni.
    ("#311", "5016c54", ["erwinkramer/bank-api"]),
    # #312 (Madde 10s): package.json mongoose/mongodb + yerel mongodb://localhost|127.0.0.1 adresi ya da MONGO*_URI/URL anahtari var, uzak MongoDB adresi yok, compose mongo kurmuyorsa pod'a atilabilir `mongo:6` yan servisi (yapilandirma kullanicisi gecici sunucuda yaratilir, port yalniz 127.0.0.1). Sinyalsiz/compose mongolu/uzak adresli projeler ayni.
    ("#312", "de65ca8", ["OpenUserJS/OpenUserJS.org"]),
    # #313 (Madde 10t): yarn v1 kurulumu `The engine "node" is incompatible with this module` ile dusunce (alt bagimliligin engines araligi yerel Node'a uymuyor) bir kez `--ignore-engines` ile yeniden denenir; repo dosyalarina yazilmaz, npm/pnpm ayni.
    ("#313", "902fef5", ["exa-studio/ApiVault"]),
    # #314 (Madde 10u): README "Run without arguments, `bin` starts the server" diyorsa ornek satirlari yalniz yonetim alt komutlariysa arguman eklenmez (`invite list` secilmiyordu); `cargo run -p X` ile ayni `-p X --bin B` derlenir (ikinci tam derleme yok). Sinyalsiz/tek kutulu projeler ayni.
    ("#314", "aff98ce", ["rim-platform/rim-server"]),
    # #315 (Madde 10v): Runner'in kurdugu atilabilir PostgreSQL yan servisi aktifken Django gunlugunde `unapplied migration(s)` + `relation ... does not exist` (UndefinedTable) varsa `manage.py migrate --noinput` bir kez (#290 SQLite yoluna eklendi); yan servissiz/dis DB ayni
    ("#315", "2ccbfa4", ["openstax/openstax-cms"]),
    # #316 (Madde 10v): .cargo/config.toml acikca x86_64-unknown-linux-musl hedefi bildiriyorsa gnu'ya zorlanmaz; konteynerde musl-tools + rustup target add ile reponun musl hedefi derlenir (gnu'da libc ioctl tip uyusmazligi E0308)
    ("#316", "4243789", ["qarax/qarax"]),
    # #317 (Madde 10v): .env.example degeri baska anahtara basvuruyorsa (DB_PASSWORD="${DB_USERNAME}") compose yan servis degiskenleri ic ice cozulur; MYSQL_PASSWORD dusmez, uygulama `Access denied` almaz
    ("#317", "d99b3c7", ["RetroAchievements/RAWeb"]),
    # #318 (Madde 10w): #306 ile npm ci calisan Java alt dizininin package.json'unda Angular CLI/devkit varsa apt'in eski Node'u (22.22.1, EBADENGINE) yerine npm ci oncesi `n 24`; Angular CLI desteklenmeyen Node'da exit 3 verir
    ("#318", "b2bb9e1", ["cezarykluczynski/stapi"]),
    # #319 (Madde 10x): README'nin belgeledigi urun binary'si (cmd/<modul adi>) dinlemeyen CLI, secilen main paketi yardimci sunucuysa framework=cli
    ("#319", "6dc073e", ["ehabterra/apispec"]),
    # #320 (Madde 10x): bildirilen Hugo surumu (netlify 0.100.2) yayimlanmamissa kaldirilan-ozellik (google_analytics_async) yeniden denemesi 0.124.1'e
    ("#320", "c022281", ["coredns/coredns.io"]),
    # #321 (Madde 10x): docker.sock bulunamadi imzasi needs_docker_socket sinifi (olcum duzeltmesi)
    ("#321", "2e1185a", ["hrishikeshdkakkad/fluidbox"]),
    # #322 (Madde 10z): pnpm ilk kurulum IGNORED_BUILDS + bayrakli yeniden deneme "Already up to date" -> --force ile yeniden baglama
    ("#322", "e739a7f", ["BenLorantfy/nestjs-zod"]),
    # #323 (Madde 10aa): cok servisli kosuda arka uc cikti/dinlemediyse yalniz on yuz dev sunucusunun (ya da HMR portunun) yaniti basari degil; sinif backend_exited (olcum duzeltmesi)
    ("#323", "57fd447", ["exa-studio/ApiVault", "steponeerror/ip-radar", "Soju06/codex-lb", "ithtelab/workbuddy-manager",
                         "megabyte0x/healthysync", "activist-org/activist"]),
    # #324 (Madde 10ab): `.nvmrc`/`.node-version` yerel Node'dan yeni olsa da package.json engines.node bir ARALIK (>=, >, <) ve yerel ana surum onu kesin karsiliyorsa #224 konteynere gecirmez (AMC-WebUI: .nvmrc 26, engines ">=24 <27", yerel 24 -> gereksiz node:26 konteyneri, 980 sn yanit yok)
    ("#324", "21fc9fc", ["yeahhe365/AMC-WebUI"]),
    # #325 (Madde 10ad): yan servisin ana makine portu degistiyse yerel dotnet run'in appsettings ConnectionStrings (loopback) kayitlari ConnectionStrings__<Ad> ortam degiskeniyle yeni porta baglanir (Moonglade: :5432 dolu -> :64907, uygulama 5432'ye baglanip dustu)
    ("#325", "e435ed6", ["EdiWang/Moonglade"]),
    # #326 (Madde 10ad): vite resolve.conditions'ta listelenen ozel kosul (@x/source) kaynak dosyaya gidiyorsa #160 o workspace bagimliligini on-derlemez (kaoto: ~112 sn gereksiz forms+kaoto derlemesi)
    ("#326", "cd4ffcc", ["KaotoIO/kaoto"]),
    # #327 (Madde 10ae): yapilandirma dosyasi .gitignore'daki, diskte olmayan goreli bir .json'u ice aktariyorsa o dosyayi yazan tek betik (build:register) baslatmadan once calisir (open-fixture-library: nuxt.config.js:3 fixtures/register.json eksik, 380951c.log:120)
    ("#327", "fe63930", ["OpenLightingProject/open-fixture-library"]),
    # #328 (Madde 10ae): Hugo `.Site.IsServer` v0.139.0'da kaldirildi; imza (can't evaluate field IsServer in type page.Site) gorulunce #310 tek yeniden deneme 0.124.1 imajinda (the-secret-bit: 6c868ad.log:18, tema google-analytics-async.html:1:15)
    ("#328", "606dd25", ["bit-orbit/the-secret-bit"]),
    # #329 (Madde 10af): ASGI nesnesi aranirken dize/docstring icindeki `app = FastAPI(` ornegi sayilmaz, yalniz ust duzey atama (VibeDoc: samples.py ornek kodu `app:app` yerine secildi)
    ("#329", "5f8023f", ["calderbuild/VibeDoc"]),
    # #330 (Madde 10af): zincirin ortasindaki `KEY=VALUE cmd` adimi kabuksuz sarmalayicida env olarak verilir (Nerimity: `&& PORT=8301 pnpm exec ...` [WinError 2])
    ("#330", "2b24e04", ["Nerimity/nerimity-server"]),
    # #331 (Madde 10af): konteynerde corepack pnpm'i engines.pnpm (sade ^/~/tam) alt surumune sabitler (python-starter-template: ^11.29.0 istenip 12.30.1 geldi)
    ("#331", "47ca79e", ["iloveitaly/python-starter-template"]),
    # #332 (Madde 10af): patch-package kullanan repoda `bun install --backend=copyfile` (or3-chat: sabit bag genel onbellegi bozdu, "Failed to apply patch")
    ("#332", "2954471", ["Saluana/or3-chat"]),
    # #333 (Madde 10ag): repo yerel yapilandirmasi (compose uygulama env, config*/database.yaml, .env.example) DB kullanici/parola/ad bildiriyorsa yan servis ayni yerel degerlerle kurulur (eagle: root/123456/eagle, Error 1045)
    ("#333", "94c34a0", ["go-eagle/eagle"]),
    # #334 (Madde 10ag): csproj npm/yarn/pnpm cagiran MSBuild hedefi (SpaRoot, Exec, Yarn.MSBuild) tasiyorsa dotnet_docker SDK konteynerine surumu bildirilen resmi Node ikilisi eklenir (referee_hub: MSB6006 yarn exited with code 1)
    ("#334", "78b0d3a", ["iqasport/referee_hub"]),
    # #335 (Madde 10ag): aws-lc-sys >= 0.37 (cmake kurulu) NASM istemez; #175 bunu konteynere gonderiyordu, yerel yol korunur (Stratum: yerel 304 sn basarili, rust_docker 972 sn cap)
    ("#335", "590e3b2", ["YEDASAVG/Stratum"]),
    # #336 (Madde 10ah): #333 yan servis girisini appsettings*.json ConnectionStrings (Npgsql/MySql bicimi, yerel host, varsayilan port) bildiriminden de alir (Moonglade: yan servis .env.example parolasi, uygulama appsettings parolasi, 28P01)
    ("#336", "e5f128e", ["EdiWang/Moonglade"]),
    # #337 (Madde 10ai): venv yorumlayicisi pyproject requires-python / poetry python araligina uydurulur; era secimi ya da calisan surum aralik disindaysa araliga uyan en yuksek kararli 3.x (StatementSensei: 3.14.9 not in <3.14)
    ("#337", "228344e", ["benjamin-awd/StatementSensei"]),
    # #338 (Madde 10aj): gec izleyici, istenen port sessizse surec agacinin baska sagliklı portunu da benimser (uygulama portu env ile degil argparse varsayilaniyla acar; ilk arama portu gormeden bitmisti; qwen-tts-webui :7860 vs :8308)
    ("#338", "c42fee6", ["licyk/qwen-tts-webui"]),
    # #339 (Madde 10aj): Vite build.outDir arka uc paketindeki StaticFiles/Jinja2Templates klasorunu gosteriyorsa on yuz ayri servis olmaz; bir kez derlenir, yalniz arka uc calisir (codex-lb: 503 Frontend assets are missing)
    ("#339", "2465ee8", ["Soju06/codex-lb"]),
    # #340 (Madde 10ak): [tool.poetry] var ama kurulabilir paket dizini yoksa `pip install .` yerine yalniz bagimliliklar kurulur (poetry install --no-root esdegeri; generative-manim: ModuleOrPackageNotFoundError)
    ("#340", "5a056e8", ["marcelo-earth/generative-manim"]),
    # #341 (Madde 10ak): Windows'ta pip derlemesi sistem basligini bulamazsa (MSVC C1083) ayni komut python imajinda bir kez denenir; apt paketleri yalniz deponun packages.txt'sinden (StatementSensei: poppler-document.h)
    ("#341", "fe745fd", ["benjamin-awd/StatementSensei"]),
    # #342 (Madde 10al): yerelde derlenip baslayan ama port acmadan sifirdan farkli kodla biten cargo uygulamasi ayni plan rust:1 imajinda bir kez denenir; eksik ayar/anahtar/veritabani/mesgul port imzalari haric (kairos-rs: #335 sonrasi yerelde `Config path outside working directory`, exit 101)
    ("#342", "97924d1", ["DanielSarmiento04/kairos-rs"]),
    # #343 (Madde 10an): dongu tavani kurulum ilerlerken 1800 sn, uygulamaya baslatma satirindan itibaren en az 600 sn (urunde kurulum siniri yok; uzun kurulum uygulamanin acilma suresini yiyordu; kuroshiro: pnpm kurulumu 9 dk 9 sn, 987 sn cap). Commit mesaji yeniden yazilmadi
    ("#343", "c54fdc0", ["usetrmnl/kuroshiro"]),
    # #344 (Madde 10ap): `exports` hedefleri kaynak olmayan ve diskte olmayan dosyalarsa `module: src/...` kardes workspace paketinin derleme ihtiyacini gizlemez (Hikarinagi/web: packages/shared dist yok, apm-node TS2307)
    ("#344", "74d686f", ["Hikarinagi/web"]),
    # #345 (Madde 10aq): yan servis ana makine portu tasininca ayar kaynagindaki `os.getenv("X", "5432")` / `process.env.X || N` / `ENV.fetch("X", N)` ESKI port varsayilani yeni porta baglanir (openstax-cms: pod :52060, Django :5432)
    ("#345", "3c1cb02", ["openstax/openstax-cms"]),
    # #346 (Madde 10aq): Laravel `database/schema/<surucu>-schema.sql` dokumu varsa migrate'ten once konteynere mariadb-client/postgresql-client kurulur (RAWeb: `mariadb: not found`, sessions tablosu yok)
    ("#346", "c6fcbf4", ["RetroAchievements/RAWeb"]),
    # #347 (Madde 10aq): `npm warn ERESOLVE overriding peer dependency` uyari satirlari npm_peer_conflict sayilmaz (Cerea: kurulum bitti, gercek sinif port_never_opened)
    ("#347", "d1c3966", ["paoloviviani/Cerea"]),
    # #348 (Madde 10ar): Go CLI kapsama analizi tek buyuk (>300 KB) kaynak dosyada iptal olmaz; #319 etkin olur (apispec: cmd/apispec closure'unda 335 KB dosya, cmd/apidiag secili kaldi)
    ("#348", "8d31115", ["ehabterra/apispec"]),
    # #349 (Madde 10ar): compose `command:` dizgesi kabuk kurallariyla bolunur, tirnaklar kalkar (RAWeb minio: `--console-address ":8900"` -> `Unable to split host port`)
    ("#349", "f39ef71", ["RetroAchievements/RAWeb"]),
    # #350 (Madde 10ar): her yan servis portu paylasilan hazir olma suresi bitmis olsa da en az bir kez yoklanir (RAWeb redis: minio sureyi tuketti, redis yoklanmadan "ulasilamaz" yazildi)
    ("#350", "47a9ef5", ["RetroAchievements/RAWeb"]),
    # #351 (Madde 10as): modul duzeyinde `from .x import` yapan ASGI giris dosyasi `uvicorn <dizin>.main:app --app-dir ..` ile baslar (healthysync, workbuddy-manager: `attempted relative import`)
    ("#351", "0191af6", ["megabyte0x/healthysync", "ithtelab/workbuddy-manager"]),
    # #352 (Madde 10as): compose `env_file` (repo ici, parolasiz) degisken kaynagi ve yerel uygulamanin baglanti ortami olur (activist: `.env.dev` DATABASE_USER bos kaliyordu)
    ("#352", "e31a3a5", ["activist-org/activist"]),
    # #353 (Madde 10as): Rust kapsayicisinda ayri `cargo build &&` kalkar, yalniz `cargo run -p X --bin X` kosar (fluidbox: Finished 6m59s sonra 246 crate yeniden, 973 sn cap)
    ("#353", "d90aca7", ["hrishikeshdkakkad/fluidbox", "xichan96/dinotty"]),
    # #354 (Madde 10at): komut onundeki KEY=VALUE atamalari da tasinan yan servis portunu alir (activist: PostgreSQL :5432 -> :61478, Django DATABASE_PORT=5432 ile Connection refused; 964dff1)
    ("#354", "964dff1", ["activist-org/activist"]),
    # #355 (Madde 10at): compose `${VAR:?msg}` cozulur ve compose uygulama servisinin yan servis ana makineli baglanti ortami (DATABASE_URL) yerel uygulamaya verilir (healthysync: `DATABASE_URL is required`, d90aca7.log)
    ("#355", "e6e34ee", ["megabyte0x/healthysync"]),
    # #356 (Madde 10au): `cannot call wasm-bindgen imported functions on non-wasm targets` paniginde #342 kapsayici denemesi atlanir (rust-ui/ui: Dioxus web paketi, ayni panik kapsayicida da, ~9 dk bosa; e6e34ee.log:457-466)
    ("#356", "d28eeff", ["rust-ui/ui"]),
    # #357 (Madde 10au): repo compose/README `manage.py makemigrations` calistiriyor, goc dosyalari gitignore'da -> runserver oncesi makemigrations+migrate yan servis veritabaninda (activist: `Dependency on app with no migrations: authentication`)
    ("#357", "a59bbc1", ["activist-org/activist"]),
    # #358 (Madde 10au): kok compose yok, deploy/ altindaki *dev* dosyasi yalniz ust uste binen derleme dosyasi -> deploy/ temel compose.yml'deki PostgreSQL yan servisi ve uygulama DATABASE_URL'i (rim-server: `missing configuration field "database_url"`)
    ("#358", "196e13f", ["rim-platform/rim-server"]),
    # #359 (Madde 10av): Runner'in kurdugu yan servis (PostgreSQL) varken Django migrate yeniden denemesi sunucuyu/pod'u DURDURMAZ, migrate sunucunun ortamiyla yerinde kosar (openstax-cms: `relation "wagtailcore_site" does not exist`, stop pod'u siliyordu)
    ("#359", "8398fc3", ["openstax/openstax-cms"]),
    # #360 (Madde 10av): Laravel dump'ini yukleyen mariadb-client 11.8 TLS ister, yerel yan servis TLS sunmaz -> kapsayicida `[client] skip-ssl` (RAWeb: `ERROR 2026 (HY000): TLS/SSL error: SSL is required`)
    ("#360", "10127ea", ["RetroAchievements/RAWeb"]),
    # #361 (Madde 10aw): `template.env` / `example.env` / `sample.env` / `env.*` da `.env` ornegi sayilir; yoksa `.env` hic uretilmiyordu (Nerimity: `PrismaConfigEnvError: Cannot resolve environment variable: DATABASE_URL`, repoda yalniz template.env var; yerel PostgreSQL yan servisi ayri aciktir)
    ("#361", "a028a5b", ["Nerimity/nerimity-server"]),
    # #362 (Madde 10aw): `nuxt start` / `next start` uretim derlemesi yokken `.nuxt/dist` hatasiyla dusuyordu -> deponun tek `nuxt build` betigi (build:nuxt) start'tan once calisir (open-fixture-library: `FATAL No build files found in /app/.nuxt/dist/server`)
    ("#362", "e686e51", ["OpenLightingProject/open-fixture-library"]),
    # #363 (Madde 10ax): compose'suz depoda `.env`/sablon yalniz localhost/127.0.0.1 DATABASE_URL (postgres) ya da REDIS_URL/REDIS_HOST bildiriyorsa pod'a atilabilir postgres/redis yan servisi (env_loopback_sidecar.py; Nerimity template.env). Uzak host, compose, Rails/Django/Rack/Mongo yollari ayni; yeniden deneme: moneygun (Rails + postgres, davranis ayni kalmali).
    ("#363", "5cf82ae", ["Nerimity/nerimity-server", "yshmarov/moneygun"]),
    # #364 (Madde 10ay, d64b8fa): kapsayicida derleme suruyorsa saglik beklemesi 900 sn sonrasi 60 sn dilimlerle en cok 2700 sn uzar (build_progress.py); 850 sn ustu basarilar butce degisikligi olarak ayri gosterilir (referee_hub 924,7 sn)
    ("#364", "d64b8fa", ["iqasport/referee_hub", "qarax/qarax", "intelligentwolf/WolfStack", "baotoq/micro-commerce"]),
    # #365 (Madde 10ay, 3db36cf): cargo/gradle son satiri `Compiling x v..` / `> Task :..` ise sessiz adim derleme sayilir; #364 qarax ve WolfStack'te 960. sn'de birakmisti (son derleme izi 300 sn'den eski)
    ("#365", "3db36cf", ["qarax/qarax", "intelligentwolf/WolfStack", "hononeko/miru"]),
    # #366 (Madde 10ay, b111f25): Java/Go/Rust kapsayici apt satirina curl + ca-certificates; `n 24` curl/wget olmadan Node indiremiyordu (stapi: "curl or wget command required", apt Node 22.22.1 EBADENGINE)
    ("#366", "b111f25", ["cezarykluczynski/stapi"]),
    # #367 (Madde 10ay, 0648cfb + b830e67 koruma): yerel Node uygulamasinda bos `MONGO*_URL=` pod'daki mongo yan servisine baglanir; yoksa uygulama bellek ici mongod'a dusuyordu (Cerea: database.ts:161)
    ("#367", "b830e67", ["paoloviviani/Cerea"]),
    # #368 (Madde 10ba, 1e0bb64): yerel uygulamada compose uygulama servisinin TUM `environment` anahtarlari (yalniz baglanti olanlar degil) .env/.env.example/`${X:-v}` degerleriyle verilir; healthysync `RuntimeError: API_TOKEN is required.` (os.environ okur); acik/kendi .env degerleri ve ucuncu taraf anahtar adlari ezilmez/verilmez
    ("#368", "1e0bb64", ["megabyte0x/healthysync"]),
    # Madde 10bb: yonetici commit'leri #368 sonrasi RULES disindaydi (#369-#522 bu satirlarda eslenmedi); asagidakiler commit govdelerindeki kanit repolariyla eslendi
    ("#461", "57b9bcd", ["steponeerror/ip-radar"]),  # #461 eki: ip-radar (d93fd1b) arka uc konteynere gecerken #139 temizligi on yuzu de kapatti
    ("#523", "2ff5f76", ["arumes31/whois"]),  # #523/#524: yerelde uretilmesi soylenen anahtar, yayin kipi sikayeti
    ("#525", "9f43e87", ["mCaptcha/mCaptcha", "duyet/glossary-rs"]),  # #525-#527: Rust bagimlilik kaynakli derleme hatalari
    ("#528", "a8016fe", ["rust-ui/ui"]),
    ("#529", "9ad7b5e", ["rari-build/rari"]),
    ("#530", "46b60d7", ["green-ecolution/green-ecolution"]),  # #530-#532; #530 eki d7ecc64
    ("#533", "6fad486", ["All-Rated-Extreme-Demon-List/aredl-backend-v2"]),  # #533/#534
    # #535 (Madde 10bb): requires-python alt siniri 3.13'un ustundaysa (">=3.15") venv o surumle kurulur; redirectioneaza backend/admin.py builtin frozendict (3.15) -> NameError
    ("#535", "d8c67a7", ["code4romania/redirectioneaza"]),
    # Madde 10bc: #368-#535 arasi yonetici/ajan urun commit'lerinin tamami (commit govdelerindeki kanit repolari; repo yoksa liste bos)
    ("#400", "02843d8", ["BenLorantfy/nestjs-zod"]),  # dev betigi araci kurulmayan paket uygulama sayilmaz, nest start ornegi calisir
    ("#401", "36789ac", ["nuxt-content/nuxt-llms", "nuxt-modules/mcp-toolkit"]),  # derlenmis runtime acan Nuxt modulu stub'tan sonra tam derlenir
    ("#402", "fbfa822", ["pimoludev/ui"]),  # build betigi olmayan workspace bagimliligi prepack ile uretilir
    ("#403", "d3b26c5", ["Hikarinagi/web"]),  # yalniz tsc calistiran bagimliligin tur hatasi uygulamayi durdurmaz
    ("#404", "d21e912", ["openwaka/openwaka", "vivliostyle/vivliostyle-cli"]),  # konteynerdeki pnpm kurulum ciktisi akitilir, JS derleme satirlari ilerleme sayilir
    ("#405", "c4be0c5", ["openwaka/openwaka"]),  # uyeye devreden kok start betiginden once uretim derlemesi
    ("#406", "74b104d", ["Crossmint/crossmint-sdk"]),  # acik npm aynasi 401 verirse kurulum asil npm deposundan bir kez denenir
    ("#407", "4774dfb", ["Crossmint/crossmint-sdk"]),  # iki ustten uzak workspace kokunun paket yoneticisi taninir
    ("#408", "b60fa36", ["shipkeepdev/shipkeep"]),  # ilk beklemeden sonra dusen surec de yeniden deneme zincirinden gecer
    ("#409", "3abdc3d", ["shipkeepdev/shipkeep"]),  # imaj indirmesi gecici ag hatasiyla kesilirse ayni komut bir kez denenir
    ("#410", "55b09f4", ["golevelup/nestjs"]),  # esit uygulama adaylarinda bulut hesabi isteyen sona birakilir
    ("#411", "15b9760", ["euanwm/OpenWeightlifting"]),  # on yuzun baglandigi yerel arka uc compose'tan bulunup birlikte acilir
    ("#412", "1a6675b", ["Crossmint/crossmint-sdk"]),  # esit adaylarda bos API anahtari isteyen uygulama sona birakilir
    ("#420", "6ee3b30", ["ghosthack/turismo", "ChoMinGi/langfuse-otel-java"]),  # mvnw ozeti zip'e aitken konteynere unzip kurulur
    ("#421", "05ed3d3", ["rajadilipkolli/spring-boot-microservices-series-v2", "terrakube-io/terrakube", "geoserver/geoserver-cloud", "citrusframework/citrus", "ghosthack/turismo", "ChoMinGi/langfuse-otel-java", "entur/anshar", "mateaix/mateclaw"]),  # cok modullu Maven'da calistirilacak modul secilir, uygulamasi olmayan depo kutuphane; c79a78c ek: satir ortasindaki /** yorum sayilmaz
    ("#422", "71ca6f0", ["citrusframework/citrus", "terrakube-io/terrakube"]),  # Maven derlemesi ilerleme olarak gorulur
    ("#423", "bffae9b", ["joinfaces/joinfaces"]),  # uygulamasi yalniz test projelerinde olan Gradle deposu kutuphane sayilir
    ("#424", "a46b3d9", ["liberusoftware/project-real-estate-laravel-php-filament"]),  # istegi 30 sn'yi asan tek is parcacikli sunucu beklenir
    ("#425", "05b3d77", ["terrakube-io/terrakube"]),  # Maven modulunun zorunlu ayarlari deponun <modul>.env ornegiyle verilir
    ("#426", "163bf7c", ["geoserver/geoserver-cloud"]),  # bagimliligi git alt modulunde uretilen Maven deposunda make hedefi once calisir
    ("#427", "40c949d", ["penguin-statistics/widget-backend"]),  # ayar sablonunun gosterdigi kardes depo konteynerde derlenir
    ("#428", "b1dd9de", ["baotoq/micro-commerce"]),  # Aspire AppHost'taki yan servisler kurulur
    ("#440", "bfdfc5a", ["myokoym/aozorasearch", "axelixlabs/axelix"]),  # alt modul alinamayinca ana depo korunur
    ("#441", "2283c40", ["iamngoni/veyra", "katayama8000/axum-ddd-rust", "Koimsurai/sora-to-ki"]),  # eksik ortam degiskeni reponun kendi dosyasindan verilip yeniden denenir
    ("#442", "a88ff68", ["katayama8000/axum-ddd-rust"]),  # varyant adli compose ve build ile kurulan veritabani taninir
    ("#443", "baf6f70", ["OregonDigital/OD2", "ElixirTeSS/TeSS"]),  # konteynerdeki uygulama compose servisinin tum ortamini alir
    ("#444", "ac7e12e", ["sh1nj1/collavre", "DFE-Digital/early-years-foundation-recovery", "manyfold3d/manyfold", "ElixirTeSS/TeSS"]),  # Rails JS on kosulu dogru Node surumu ve paket yoneticisiyle kurulur
    ("#445", "eb9dc68", ["manyfold3d/manyfold"]),  # gelistirme blogu SQLite ise db:prepare eklenir
    ("#446", "0980b6f", ["metaflop/metaflop-www"]),  # eski imajda kilitteki Bundler, kaynak gem ve Node yedegi
    ("#447", "5fe9771", ["metaflop/metaflop-www"]),  # config/db.yml orneginden yerel MySQL/PostgreSQL yan servisi
    ("#460", "b8ea44b", ["therealpan/scout", "DerRobin99/smart-drink-fridge", "steponeerror/ip-radar"]),  # POSIX modulu isteyen Python uygulamasi Linux imajinda denenir
    ("#462", "7ec369d", ["letsrevel/revel-backend"]),  # GDAL eksigi Linux imajinda yeniden denenir
    ("#463", "7ec369d", ["exa-studio/ApiVault"]),  # Windows mutlak yolu ESM adresi sanilmaz
    ("#464", "169614a", ["letsrevel/revel-backend", "code4romania/redirectioneaza"]),  # compose extends cozulur
    ("#465", "169614a", ["code4romania/redirectioneaza"]),  # compose container_name cozulur
    ("#466", "fe7f7f9", ["gnacho/netpulse", "polius/FileSync", "code4romania/redirectioneaza"]),  # eksik ortam degiskeni depodaki ornek degerle yeniden denenir
    ("#467", "43fa203", []),  # Streamlit betiginin gercekten calistigi dogrulanir (repo kaniti yok)
    ("#468", "7955628", ["dj-bolt/django-bolt"]),  # NASM'siz Windows'ta aws-lc-sys hazir nesneleri
    ("#469", "b382d48", ["dj-bolt/django-bolt"]),  # kaynakta olmayan `<betik> start` komutu uretilmez
    ("#470", "79a60df", ["jiahuang-ai/PVI-DPO", "shlokchorge/Fine-Tuning-QWEN2vl"]),  # kok betigin istedigi gradio/streamlit kurulur
    ("#471", "0c7aafc", ["mason369/AI-RVC"]),  # Python surumu deponun dagitim dosyalarindan secilir
    ("#472", "13158e2", ["opendatateam/udata"]),  # belgede tam ornegi verilen eksik yapilandirma dosyasi uretilir
    ("#473", "e355fce", ["ChurtLabs/FlintTrade"]),  # Flask giris dosyasi yoksa depodaki Dockerfile kullanilir
    ("#474", "b7843b1", ["opendatateam/udata"]),  # Django olmayan manage.py kendi sunucu komutuyla baslar
    ("#480", "8c0d33d", ["juntagrico/juntagrico"]),  # migrate surerken app_error isareti kosuyu kestirmez
    ("#481", "7bc7a1c", ["hhandhuan/ku-bbs", "OpenReservation/OpenReservation"]),  # baglanti ayari adina degil degerine gore tasinir
    ("#482", "ad36c51", ["rafaelfgx/Architecture", "safe-global/safe-client-gateway"]),  # SQL Server yan servisi; ayni porttaki test veritabani atlanir
    ("#483", "2da3193", ["hhandhuan/ku-bbs"]),  # compose komutundaki $$, ${VAR} ve entrypoint islenir
    ("#484", "a1e3aaf", ["hhandhuan/ku-bbs", "ardinbig/storm-api", "safe-global/safe-client-gateway"]),  # compose'un bagladigi repo ici baslangic dosyalari kopyalanir
    ("#485", "0fb09ed", ["safe-global/safe-client-gateway"]),  # compose ports icindeki ${VAR} cozulur
    ("#486", "8c20984", ["booklore-app/booklore", "marinasundstrom/YourBrand", "palavido-dev/gratis-gis", "opsre/go-ldap-admin"]),  # gorevine gore adlandirilmis compose dosyalari okunur
    ("#487", "e997f81", ["MQEnergy/go-skeleton"]),  # ayar dosyasindaki yerel DB/Redis adresinden yan servis
    ("#488", "0538fbb", ["vulnwatch/sentinel", "palavido-dev/gratis-gis"]),  # commit'li Alembic/Prisma gocu yan servis veritabaninda uygulanir
    ("#489", "c1c6b16", ["palavido-dev/gratis-gis"]),  # README'deki cp .env.example apps/x/.env kopyalari yapilir
    ("#490", "cb28534", ["palavido-dev/gratis-gis"]),  # compose'un yerelde derledigi veritabani imaji derlenir
    ("#491", "89187f2", ["sbaerlocher/savvy"]),  # compose'ta tanimlanmayan veritabani adi icin yan servis
    ("#492", "1a3d221", ["mukulmantosh/go-ecommerce-app"]),  # os.Getenv ile DB_* okuyan Go uygulamasina yan servis
    ("#493", "06466a9", ["eusonlito/GPS-Tracker"]),  # DB_CONNECTION yazmayan Laravel deposuna yan servis ve PDO surucusu
    ("#494", "770043d", ["Gaeuly/shorty-api"]),  # deponun SQLite kurulum betigi sunucudan once calisir
    ("#495", "974a28b", ["safe-global/safe-client-gateway"]),  # .env.sample.json listesinden zorunlu .env uretilir
    ("#496", "e3d242a", ["klinux/gocdnext", "euanwm/OpenWeightlifting"]),  # on yuzun compose'taki kendi arka ucu pod'da calisir
    ("#497", "35a9ef7", []),  # alt klasor ayar dosyasi ust compose'u golgelemez (repo kaniti yok)
    ("#520", "313735e", ["ElixirTeSS/TeSS"]),  # compose'taki Solr yan servis olarak baslatilir
    ("#521", "1116658", ["Shmakov/Honeypot"]),  # sablondaki gecersiz sertifika yolu .env'e etkin yazilmaz
    ("#522", "1116658", ["DFE-Digital/early-years-foundation-recovery"]),  # Rails anahtari .env'e etkin yazilmaz
    ("#524", "2ff5f76", ["arumes31/whois"]),  # yayin kipi sikayeti gelistirme kipiyle denenir
    ("#526", "9f43e87", ["duyet/glossary-rs"]),  # registry'den dusen crate cargo update -p ile cikarilir
    ("#527", "9f43e87", ["duyet/glossary-rs"]),  # pq-sys icin konteyner yolu
    ("#531", "46b60d7", ["green-ecolution/green-ecolution"]),  # tarifteki wasm-pack adimi calisir
    ("#532", "46b60d7", ["green-ecolution/green-ecolution"]),  # vite Network portu okunur
    ("#534", "6fad486", ["All-Rated-Extreme-Demon-List/aredl-backend-v2"]),  # compose'un degersiz biraktigi adlar compose gibi verilir
    # Madde 10bc: leftovers yeniden acma (105 kumesi)
    ("#536", "b9d5266", ["davefx/clipboardwire"]),  # #536: GTK -sys crate'i (gdk-sys) icin konteynerde libgtk-3-dev; 551180a.log:557-597
    # Madde 10bd: #537 geri alindi; #538/#539 yeni, #540-#569 baska dalin
    ("#538", "1ce4f89", ["code4romania/redirectioneaza"]),  # X_HOST yan servise cevrilince kardes X_PORT (DATABASE_PORT 5432) verilir; d8c67a7.log:948
    ("#539", "4c206d0", ["ElixirTeSS/TeSS"]),  # git sembolik baglari Windows'ta duz dosya: konteynerde klonlanir; 132ac7d.log:3462
    # Madde 10be: ana koda alinan #540-#562 (ajan/python), #570-#581 (ajan/node), #590-#594 (yonetici), #595 (ofis); repolar commit govdelerinden
    ("#540", "fb138eb", ["jolovicdev/shandu", "mituan-ai/PaperBanana-CN", "sting11k/erasedub", "deadjoe/yue2_groove",
                         "olioDuan/CiteDeck", "kekzl/PromptMill"]),
    ("#541", "e83c179", ["GiovanniPasq/agentic-rag-for-dummies", "light-and-ray/Minimalistic-Comfy-Wrapper-WebUI",
                         "machinelearningZH/simply-simplify-language", "roniemartinez/real-time-charts-with-flask",
                         "vicorio27/cozmo-companion"]),
    ("#542", "9917eef", ["gramps-project/gramps-web-api", "ikp4success/shopasource", "opendatacube/datacube-ows",
                         "slatinsky/DiscordChatExporter-frontend"]),
    ("#543", "b684f59", ["yfge/ai-video-studio", "TruePPM/trueppm", "Monamoxie/metton-app", "bitmakerla/estela",
                         "davidefiocco/streamlit-fastapi-model-serving"]),
    ("#544", "57aa677", ["hugotex-dev/HugoTeX", "jetsung/hugo-side"]),
    ("#545", "cad3a36", ["MrDevAnony/MyIP"]),
    ("#546", "4859c0f", ["abrahamalen/alen-abraham.github.io"]),
    ("#547", "3a64bfa", ["srtab/daiv"]),
    ("#548", "5837067", ["WendellAdriel/laravel-idempotency", "irazasyed/telegram-bot-sdk", "zdanovichnick/dotnet-pilot"]),
    ("#549", "be55b0d", []), ("#550", "be55b0d", []), ("#551", "be55b0d", []), ("#552", "be55b0d", []),  # #549-#554 tek commit
    ("#553", "b91c0d2", []),
    ("#554", "be55b0d", []),
    ("#555", "794a8c8", ["CaviraOSS/PageLM", "DanielSarmiento04/kairos-rs", "YEDASAVG/Stratum", "ciliverse/cilikube",
                         "myccarl/ai-shortVideo-pipeline", "roshan-raj/Alumni-Connect", "emonney/QuickApp"]),
    ("#556", "794a8c8", ["roshan-raj/Alumni-Connect"]),
    ("#557", "55db3c6", ["therealpan/scout"]),
    ("#558", "55db3c6", ["therealpan/scout"]),
    ("#559", "00cbd0d", ["usetrmnl/kuroshiro"]),
    ("#560", "08b19c1", ["damienbod/AngularWebpackVisualStudio", "MateoCerquetella/agentum"]),
    ("#561", "08b19c1", ["damienbod/AngularWebpackVisualStudio"]),
    ("#562", "36bbe91", ["polius/FileSync"]),
    ("#570", "2203bc3", ["arumes31/whois"]),
    ("#571", "0ebbfe0", ["vicorio27/cozmo-companion"]),
    ("#572", "c97a8ba", ["duyet/glossary-rs"]),
    ("#573", "c4971fa", ["openwaka/openwaka"]),
    ("#574", "72a488c", ["green-ecolution/green-ecolution"]),
    ("#575", "72a488c", ["opendatacube/datacube-ows"]),
    ("#576", "0f148ff", ["gramps-project/gramps-web-api"]),
    ("#577", "19e0669", ["olioDuan/CiteDeck"]),
    ("#578", "048fe6c", ["mCaptcha/mCaptcha", "rust-ui/ui"]),
    ("#579", "64c3f47", ["All-Rated-Extreme-Demon-List/aredl-backend-v2"]),
    ("#580", "133135f", ["Crossmint/crossmint-sdk"]),
    ("#581", "17f7382", ["ikp4success/shopasource"]),
    ("#590", "63cc551", ["sting11k/erasedub", "jolovicdev/shandu"]),
    ("#591", "62d44e8", ["abrahamalen/alen-abraham.github.io"]),  # PYTHONUTF8=1; b7e428e.log cp1252 UnicodeDecodeError
    ("#592", "b6b632b", ["ikp4success/shopasource"]),
    ("#593", "3892ac7", ["jetsung/hugo-side"]),
    ("#594", "3892ac7", ["abrahamalen/alen-abraham.github.io"]),
    ("#595", "920b55a", ["davidefiocco/streamlit-fastapi-model-serving", "mason369/AI-RVC"]),  # 63cc551.log:109-122,:403; f341548.log:7,:209
    # #640 (Madde 10bf): kayit 1640 listens_elsewhere 1106,6 sn; 920b55a.log uygulama https://0.0.0.0:8000 sundu, saglik yalniz http denendi
    ("#640", "3d009b6", ["srtab/daiv"]),
    # Madde 10bg: kuru plan denetimi. #620 (776b2f0 govdesi AI-RVC d8c67a7.log:676 onnxruntime); #644: Docker motoru kapsayici beklerken koptu
    ("#620", "776b2f0", ["mason369/AI-RVC"]),
    ("#644", "d3c9b48", ["liberusoftware/project-real-estate-laravel-php-filament", "iloveitaly/python-starter-template"]),  # 4dde2e7.log:1567; d90aca7.log:1352
    # Madde 10bh: RULES disi kalmis son urun commit'leri. #641/#642 daiv (1122,6 -> 378,4 sn); #643 estela d3c9b48.log:378 pkg_resources; #645 ai-shortVideo 85bdd52.log:367-370 daocloud ayna
    ("#641", "c038bb6", ["srtab/daiv"]),
    ("#642", "5eb787e", ["srtab/daiv"]),
    ("#643", "85bdd52", ["bitmakerla/estela"]),
    ("#645", "aefe59e", ["myccarl/ai-shortVideo-pipeline"]),
    # Madde 10bh (yeni kurallar): #646 waterline e7d2f80.log:12-15 integration compose mysql + testbench.yaml sqlite; #647 estela 46f1643.log:337-374 DB_PORT=port;
    # #648 dotnet-pilot e7d2f80.log:54 stdio MCP araci (PackAsTool + Host.CreateApplicationBuilder) kapsam disi CLI sayilmali
    ("#646", "32baa5c", ["durable-workflow/waterline"]),
    ("#647", "8fe1a58", ["bitmakerla/estela"]),
    ("#648", "07dc3b5", ["zdanovichnick/dotnet-pilot"]),
    # Madde 10bh: bu is surerken ana koda inen ajan/yonetici Fix'leri (RULES disi kalmasin); kanit: her commit govdesinin "Neden" satiri
    ("#600", "92dd91f", ["TruePPM/trueppm", "Monamoxie/metton-app", "exa-studio/ApiVault"]),
    ("#601", "60cd2a1", ["Monamoxie/metton-app"]),
    ("#602", "900936a", ["TruePPM/trueppm"]),
    ("#603", "3d54feb", ["yfge/ai-video-studio"]),
    ("#604", "16cf799", ["exa-studio/ApiVault"]),
    ("#605", "412c0b7", ["yfge/ai-video-studio"]),
    ("#650", "4055495", ["rust-ui/ui"]),
    ("#651", "da8dee7", ["mCaptcha/mCaptcha"]),
    ("#652", "c89284e", ["openwaka/openwaka"]),
    ("#653", "a2cb7a9", ["Crossmint/crossmint-sdk"]),
    ("#654", "d87c0b7", ["duyet/glossary-rs", "openwaka/openwaka"]),    # Madde 10bh (devam): sonradan inen ajan Fix'leri; repolar commit govdesinin "Neden" satirindan; #607 govdesinde repo adi YOK, #600 govdesinin cok servisli repolari (TruePPM, metton-app) varsayildi
    ("#606", "8102628", ["davidefiocco/streamlit-fastapi-model-serving"]),
    ("#607", "e9558c3", ["TruePPM/trueppm", "Monamoxie/metton-app"]),
    ("#608", "dc83038", ["yfge/ai-video-studio"]),
    ("#609", "2286aaa", ["pretalx/pretalx"]),
    ("#610", "3993a90", ["MQEnergy/go-skeleton"]),
    ("#655", "5cbc5d9", ["Monamoxie/metton-app"]),
    ("#656", "2e755f6", ["Monamoxie/metton-app"]),
    ("#657", "2d49e9f", ["Monamoxie/metton-app"]),
    ("#658", "ccb28f9", ["Crossmint/crossmint-sdk"]),
    ("#659", "0bf1ced", ["usetrmnl/kuroshiro"]),
    ("#660", "eb22e0f", ["shipkeepdev/shipkeep"]),
    ("#670", "efe28c8", ["rust-ui/ui"]),
    ("#661", "07c6535", ["exa-studio/ApiVault"]),
    ("#662", "95366e3", ["exa-studio/ApiVault"]),
    ("#671", "c0d6ac7", ["rust-ui/ui"]),
    ("#672", "ba3138f", ["TruePPM/trueppm"]),            # Madde 10bi: psycopg[binary] ekstrasi
    ("#673", "e6aa02f", ["Monamoxie/metton-app"]),       # Madde 10bi: X_PORT yayimlanan ana makine portu
    ("#674", "2fb99eb", ["exa-studio/ApiVault"]),         # #666 ile değişti (paket adı listesi yerine kurulu dosyaya bakılır)
    ("#666", "1a5a21e", ["exa-studio/ApiVault"]),         # kapsayicida eksik pkg_resources: kurulu paket istiyorsa setuptools<81
    # Madde 10bk: ajan/python kurallari; #675 yerine #616 (leftovers.md, yonetici notu 12-25 07:58)
    ("#615", "01f09a8", ["eusonlito/GPS-Tracker"]),       # key:generate sonrasi config:clear
    ("#616", "54f9008", ["RetroAchievements/RAWeb"]),     # etkin Redis istemcisi phpredis ise eklenti kurulur
    ("#617", "a2d299f", ["vulnwatch/sentinel"]),          # alt klasor .env tahmini kok compose'u gizlemez
    ("#618", "120086b", ["bitmakerla/estela"]),           # bos ALLOWED_HOSTS degiskenine yerel adres
    # Madde 10bl: 1719 sonrasi inen ajan/yonetici Fix'leri; repolar her commit govdesinin "Neden" satirindan
    ("#675", "3dedff0", ["RetroAchievements/RAWeb"]),     # Laravel redis: predis/phpredis (#616 ile ayni repo; ilk plan)
    ("#680", "76652ac", ["TruePPM/trueppm"]),             # sessiz kalan uygulanmamis goc yan serviste
    ("#740", "751ecea", ["usetrmnl/kuroshiro"]),          # arayuz beklenirken dongu kosuyu kesmez
    ("#741", "6de1f38", ["Breeze/temphire.angular"]),     # cok servisli kosuda konteyner kendi suresini alir
    ("#742", "bf6ebf8", ["Monamoxie/metton-app"]),        # uzun kurulumdan sonra baslatilmadan kesilmez (8595d80 daraltma)
    ("#682", "8e451f0", ["OpenLightingProject/open-fixture-library"]),  # sessiz kurulum docker top ile taninir
    ("#683", "a8cb0d5", ["opennavo/OpenNavo"]),           # gec izlemede yavas sayfa kesilmez, 5xx bildirilir
    ("#684", "8f066aa", ["eusonlito/GPS-Tracker"]),       # deponun db:seed komutu goclerden sonra
    ("#685", "a04c071", ["katayama8000/axum-ddd-rust"]),  # compose environment portu yayimlanan port
    ("#743", "ae5abc0", ["bitmakerla/estela"]),           # paket indirme ag kesintisinde kurulum bir kez yinelenir
    # Madde 10bl: 1719 sonrasi dususlerden
    ("#744", "4e4da20", ["RetroAchievements/RAWeb"]),     # uzun db:seed artisan serve'i bekletmez (arka planda)
    ("#745", "9b557f3", ["Nerimity/nerimity-server"]),    # ortam ornegindeki API_PORT'a arac portu verilir
    # Madde 10bm: ana koda inen python/ajan Fix'leri (RULES disi kalmasin); kanit repolari commit govdelerinin "Neden" satirindan
    ("#686", "4866749", ["sbaerlocher/savvy"]),           # kimligi bos OAuth grubunun example.com adresleri bosaltilir
    ("#687", "651e707", ["pretalx/pretalx"]),             # kapsayicidaki django gocu kurulmus kapsayicinin icinde kosar
    ("#688", "3566443", ["kromatv/kroma"]),               # Node+Rust isteyen depo kendi Dockerfile'iyla calisir
    ("#689", "9e87b31", ["davidefiocco/streamlit-fastapi-model-serving"]),  # tarihli kurulum -r disi paketleri de kurar
    ("#690", "f8c326b", ["euanwm/OpenWeightlifting"]),    # Go modulunun eksik ic paketi cp -r adimiyla konur
    ("#691", "0f7608f", ["sbaerlocher/savvy"]),           # ek arayuz beklemesi kurulum ilerledikce uzar
    ("#746", "b65f8a9", ["ardinbig/storm-api"]),          # yan servisle ayni adli kullanici adi konak sayilmaz
    ("#692", "337736b", ["OpenLightingProject/open-fixture-library"]),  # basladigi yazilip bittigi yazilmayan JS derlemesi acik is
    ("#693", "9e5e45c", ["ehabterra/apispec"]),           # READMEdeki kabuk yorumu arguman olmaz
    ("#694", "9446653", ["ehabterra/apispec"]),           # "starting on http://localhost:P" loopback dinleyen sunucu
    ("#695", "56827dc", ["opennavo/OpenNavo"]),           # birden cok cmd/ varken dinleyen main secilir
    ("#760", "4bbaa19", ["OpenLightingProject/open-fixture-library"]),  # node_modules adli birimde (npm install 7-18 dk -> ~23 sn)
    ("#761", "4bbaa19", ["OpenLightingProject/open-fixture-library"]),  # npm run dev --host secenegi
    ("#762", "53a6edc", ["AsterCommunity/AsterYggdrasil", "qarax/qarax", "intelligentwolf/WolfStack"]),  # cargo target/ adli birimde
    ("#764", "555d809", ["pretalx/pretalx"]),             # Java/.NET/ara npm ciktilari adli birimde (#763 ayni commit)
    ("#765", "c1b4fb2", ["exa-studio/ApiVault"]),         # Python 3.12+ ortaminda calismayan eski six yukseltilir
    # Madde 10bo: master'a inen #766-#771 ve bu isin #778'i (RULES disi kalmasin); repolar commit govdelerinin "Neden" satirindan
    ("#766", "1ddd2b5", ["exa-studio/ApiVault", "Abolfazlrwm/docubot", "code4romania/redirectioneaza", "kanishka-linux/reminiscence", "openstax/openstax-cms", "shipkeepdev/shipkeep"]),  # cokmus yeniden yukleyici surec bitmis sayilir
    ("#769", "20fb04f", ["TruePPM/trueppm"]),             # goc ciktisi akar, ilerledikce suresi uzar
    ("#770", "735c837", ["ardinbig/storm-api"]),          # uygulamanin calistirmadigi sqlx gocleri yan serviste tamamlanir
    ("#771", "c4f9936", ["RetroAchievements/RAWeb"]),     # Laravel arayuzu sunucudan once ayni kapsayicida derlenir
    ("#778", "658a627", ["dj-bolt/django-bolt"]),         # pip derlemesi Windows arac takimini bulamazsa Linux imajinda (Rust icin rustup)
    # Madde 10bo: #773-#775 ve #777 (master'da, RULES'a girmemisti); #776 (pip/cargo onbellek hizi) belirli repo bildirmez
    ("#773", "75a79bc", ["vol1ura/Sat_9am_5km", "lylo/pagecord", "yshmarov/moneygun", "quintel/etengine"]),  # tailwindcss-rails CSS'i sunucudan once uretilir
    ("#774", "0598a53", ["damienbod/AngularWebpackVisualStudio"]),  # kapsayicidaki npm ERESOLVE bir kez --legacy-peer-deps ile denenir
    ("#775", "6cf0bc2", ["RustyRAG/RustyRAG"]),           # README'deki birden cok sayfadan uygulamanin sundugu secilir
    ("#777", "1b6e8d2", ["exa-studio/ApiVault"]),         # kullanici bildirmeyen veritabani servisi uygulamanin girisiyle acilir
    # Madde 10bo (ikinci kisim): is sirasinda master'a inen #779-#785 ve #790; repolar commit govdelerinin "Neden" satirindan
    ("#779", "38e3168", ["Deali-Axy/StarBlog", "vol1ura/Sat_9am_5km"]),  # web servisinin koku kalici 5xx ise cok servisli kosu basari sayilmaz
    ("#780", "df0a7f2", ["Deali-Axy/StarBlog"]),          # uygulanmayan EF Core gocleri sunucudan once bir kez calisir (#778 cift numarasi)
    ("#781", "1aebb08", ["pretalx/pretalx"]),             # kapsayici ici goc, `shell` komutu ezilmis depoda da calisir
    ("#782", "52bccba", ["manyfold3d/manyfold"]),         # acilista eksik harici komutun Debian paketi bir kez kurulur
    ("#783", "e65f404", ["AsterCommunity/AsterYggdrasil"]),  # Node'suz imajda deponun Node surumu ve paket yoneticisi
    ("#784", "970f4bc", ["euanwm/OpenWeightlifting"]),    # kapsayicida sessiz suren Go derlemesi beklemeyi uzatir
    ("#785", "eb3562b", ["kromatv/kroma"]),               # Dockerfile'daki agir Rust release profili gecici kopyada hafifletilir
    ("#790", "3eef837", ["Koimsurai/sora-to-ki"]),        # arka uc kosarken depo kokundeki web arayuzu de acilir
    ("#791", "44af575", ["safe-global/safe-client-gateway"]),  # node imajinda yarn yoksa corepack ile kurulur; yarida kalan yan servis indirmesi yinelenir
    ("#792", "f229c8f", ["liberusoftware/project-real-estate-laravel-php-filament"]),  # PHP kapsayicisinin hazirligi surerken kosu kesilmez
    # Madde 10bp: #793-#797 (#796 numarali commit yok) ve RULES disinda kalmis #611-#614, #621-#627, #663-#665, #763; repolar commit govdelerinin "Neden" satirindan.
    # #600 (#592/#621/#624'un cok servisli yeniden denemesi) ve #776 (pip/cargo onbellek hizi) belirli repo bildirmez
    ("#793", "c9759cb", ["golevelup/nestjs"]),            # kitaplik deposunun integration/ test uygulamasi depo uygulamasi sayilmaz
    ("#794", "ce522e0", ["mx-space/core"]),               # uygulamanin kisa buldugu kendi gizli degeri yerelde rastgele uretilir
    ("#795", "ac3d4ac", ["mx-space/core"]),               # deponun kosucusu cokmus sunucuda dosya degisikligi bekliyorsa bekleme erken biter
    ("#797", "cd17cc3", ["Deali-Axy/StarBlog"]),          # tr-TR Windows'ta yerel .NET sureci en-US kulturuyle calisir
    ("#611", "21731ef", ["rim-platform/rim-server"]),     # sablonda bos veritabani parolasi tanimsiz sayilir
    ("#612", "2680d81", ["rim-platform/rim-server"]),     # SeaORM goc kasasi pod veritabaninda sunucudan once calisir
    ("#613", "201bd4c", ["iloveitaly/python-starter-template", "rim-platform/rim-server"]),  # uygulamanin kendi adresi yerel adresle verilir
    ("#614", "d813bfb", ["manyfold3d/manyfold"]),         # uygulama katilmadan kaybolan pod motor kopmasi sayilir
    ("#621", "9e3ca48", ["gnacho/netpulse"]),             # reddedilen yer tutucu yerine yerelde rastgele deger
    ("#622", "db922d8", ["bitmakerla/estela"]),           # sabitlerin uretildigi Python surumu secilir
    ("#623", "025e35d", ["bitmakerla/estela"]),           # derlenemeyen paketin sabiti gevser, oteki sabitler kalir
    ("#624", "e94c21b", ["ikp4success/shopasource"]),     # compose yoksa veritabani CI services tanimindan kurulur
    ("#625", "ebabdae", ["opendatacube/datacube-ows"]),   # README'nin kok .env kopyasi sablon adindan bagimsiz
    ("#626", "608b1e8", ["opendatacube/datacube-ows"]),   # README'nin ana compose ile actigi dosyadaki veritabani da kurulur
    ("#627", "b0885d4", ["opendatacube/datacube-ows"]),   # compose'un bagladigi ayar klasoru Dockerfile uygulamasina salt okunur verilir
    ("#663", "5dff6a5", ["activist-org/activist", "nuxt-hub/core", "una-ui/una-ui", "exa-studio/ApiVault"]),  # duyurulmayan yan port uygulama diye benimsenmez
    ("#664", "683dd3f", ["davidefiocco/streamlit-fastapi-model-serving"]),  # uv'nin yazdigi ABI etiketlerine gore Python surumu
    ("#665", "dc61572", ["Crossmint/crossmint-sdk"]),     # yerel calistirma adimindaki derleme de beklemeyi uzatir
    ("#763", "555d809", ["pretalx/pretalx"]),             # Java/.NET/ara npm ciktilari adli birimde (#764 ile ayni commit)
    # Madde 10bq: #798/#799 (8a606a8, 9912bec) 10bp'den sonra indi; repolar commit govdelerinin "Neden" satirindan.
    ("#798", "8a606a8", ["OpenReservation/OpenReservation"]),  # argumansiz CreateSlimBuilder: adres ASPNETCORE_URLS ile, launch profili kapali
    ("#799", "9912bec", ["mx-space/core"]),               # uygulamanin tanimadigi --host secenegi olmadan bir kez yeniden denenir
    # Madde 10bs: #788/#789 10bq/10br'den sonra indi; repolar commit govdelerinin "Neden" satirindan.
    ("#788", "cbbe641", ["terrakube-io/terrakube"]),      # Maven derlemesi Docker imaji uretmez (build-image-no-fork docker.sock bulamadi)
    ("#789", "a5a1be1", ["kromatv/kroma"]),               # kok durumu tarayici basligiyla sorulur (yalniz root_status olcumu, basari karari degil)
    ("#796", "04feaa6", ["terrakube-io/terrakube"]),      # ${revision} surumlu cok modullu projede POM'lar kurulurken duzlestirilir (yonetici)
    ("#800", "1190620", ["openstax/openstax-cms"]),       # Django ilk pencereden sonra acilirsa gec 5xx'te yan servis veritabaninda bir kez migrate
    # Madde 10bt: #802 (yonetici, 10bs sonrasi) ve bu isin #803'u
    ("#802", "c7f16a3", ["hononeko/miru"]),               # Gradle derlemesi `-x check`: testsiz kosuda koverVerify %0 kapsamla derlemeyi dusurmez
    ("#803", "5e2dbac", ["DFE-Digital/early-years-foundation-recovery"]),  # kok 3xx yerel yonlendirmesi 5xx'e variyorsa basari yazilmaz (yanlis basari)
    # Madde 10bt: #804 (yonetici) WolfStack derlemesi Docker motorunu dondurdu; ayni anda kosan stapi de dustu
    ("#804", "fb4b9ee", ["intelligentwolf/WolfStack", "cezarykluczynski/stapi"]),  # uygulama konteynerine bellek siniri (motor bellegi - 768 MB, takasla 1,6 kati)
    # Madde 10bt: #805-#807 (yonetici, mola sonrasi) streamlit-echarts'in ve StatementSensei'nin yanlis basarisi/dususu
    ("#805", "1b59dbb", ["andfanilo/streamlit-echarts"]),  # asset_dir bildiren ama derlenmemis bilesen arayuzu uygulamadan once derlenir
    ("#806", "4310a12", ["benjamin-awd/StatementSensei"]),  # baslatici betik yerine acilan uygulama calistirilir (Streamlit CLI cift cagrisi)
    ("#807", "57fb60d", ["andfanilo/streamlit-echarts"]),  # npm ERESOLVE yeniden denemesi npm ci'yi de kapsar
    # Madde 10bu: #808 (yonetici) 10bt'den sonra indi; repo commit govdesinin "Neden" satirindan
    ("#808", "bd3f2e5", ["cezarykluczynski/stapi"]),      # Spring Boot uygulamasi alt projedeyse o proje calistirilir ('Task run not found')
    # Madde 10bu: #809 ve #810 (yonetici) 10bu sirasinda indi; commit govdelerinin "Neden" satirindan
    ("#809", "50e8ad1", ["hononeko/miru"]),               # 'AUTH_SESSION_SECRET: must be at least 32 characters' kisa gizli deger cumlesi iki noktali/Zod bicimiyle de taninir
    ("#810", "38e81f0", ["intelligentwolf/WolfStack"]),   # konteyner takasi 512 MB ile sinirli (#804 sinirina ragmen uc kez Docker donmasi)
    # Madde 10bu: #811 (yonetici) crosswords 38e81f0'in 'Neden' satirindan
    ("#811", "c3865cf", ["saccofrancesco/crosswords"]),   # eksik Streamlit gizli degeri (StreamlitSecretNotFoundError) missing_env_or_secret olarak siniflanir
    # Madde 10bu: #812 ve #813 (yonetici) commit govdelerinin "Neden" satirindan
    ("#812", "b9fa563", ["cezarykluczynski/stapi"]),      # ayar dosyasindaki yerel veritabani (jdbc:postgresql://localhost) yan servis olarak acilir
    ("#813", "22c0bd1", ["hononeko/miru"]),               # bellekten oldurulen Gradle derlemesi (daemon disappeared) paralelsiz bir kez surdurulur

    # Madde 10bv: #814 (yonetici) commit govdesinin "Neden" satirindan
    ("#814", "7a4d7de", ["mateaix/mateclaw"]),            # Docker deposundan kaybolan katman (content digest not found) kalici sayilmaz, yeniden indirilir
    # Madde 10bv: #815 ve #816 (yonetici) commit govdelerinden; docker_pull_retry kaybolan katman kurali ilk kez 3961d92 (bu is, ayni numarayla etiketlendi)
    ("#815", "2de7d92", ["cezarykluczynski/stapi", "shipkeepdev/shipkeep"]),  # imaj temizligi yan denemenin indirmesini bozmaz (failed commit on ref / No such image)
    ("#816", "56394b5", ["cezarykluczynski/stapi"]),      # indirilirken kaybolan katman (failed commit on ref layer-sha256) bir kez yeniden indirilir; 3961d92 ile ayni kural
    # Madde 10bv: #817 ve #818 (yonetici) commit govdelerinin "Neden" satirindan
    ("#817", "7971c4b", ["davefx/clipboardwire"]),         # panoyu/klavyeyi okuyan masaustu istemcisi yerelde degil deponun Dockerfile'iyla (sunucu 8484) calisir
    ("#818", "6da2257", ["shipkeepdev/shipkeep"]),         # gizli dosyanin (kek) erisimi sahibine daraltilip dogrulanir (Windows izin biti yok)
    # Madde 10bw: #819, #820, #822 (yonetici, fef1de9/aab0f71/0cd47cb) ve #823 (bu is) commit govdelerinden
    # Madde 10bx: #819/#820 numaralari iki is ofisinde cakisti; 0cd47cb birlesimi tek kod yolu birakti (fef1de9 writable_home_retry
    # ve test dosyasi birlesimde dusuruldu). Gecerli eslesme: #819 = 6787a46 (shipkeep tum gunlugu tarar), #820 = 741804d (clipboardwire HOME=/tmp)
    ("#819", "6787a46", ["shipkeepdev/shipkeep"]),         # gizli dosya iletisi gunlugun basinda da bulunur (son 80 satir siniri kalkti)
    ("#820", "741804d", ["davefx/clipboardwire"]),         # ev dizinsiz (useradd -M) Dockerfile kullanicisiyla docker run -e HOME=/tmp
    ("#822", "0cd47cb", ["mateaix/mateclaw"]),             # birlesimde cozulen sozcukleriyle anilan degisken (JWT_SECRET) surumu
    ("#823", "25c4f0c", ["dj-bolt/django-bolt"]),          # README'sinde sunucu komutu olan example/ projesi varsa paket library (kapsam disi) sayilmaz
    # Madde 10bx: #830 (a2fbcb3) commit govdesinin "Neden" satirindan
    ("#830", "a2fbcb3", ["hononeko/miru"]),               # bellegi sinira sigmayan Gradle/Kotlin derlemesi bastan hafif ayarla (~/.gradle/gradle.properties) kosar
    # Madde 10bx: #831 (bu isin kurali; shipkeep 1887 API_PORT=3000 varsayilaninda acildi)
    ("#831", "aea9372", ["shipkeepdev/shipkeep"]),         # web portunu config.get('API_PORT') ile okuyan uygulamaya arac portu API_PORT olarak da verilir
    # Madde 10bx: #832 (yonetici, 60e0719) commit govdesinin "Neden" satirindan
    ("#832", "60e0719", ["shipkeepdev/shipkeep"]),         # denemenin actigi compose kapsayicilari deneme sonunda kaldirilir (her denemede dort kapsayici kaliyordu)
    # Madde 10bz: #833 ve #834 (yonetici, ce89317) commit govdesinin "Neden" satirlarindan
    ("#833", "ce89317", ["OregonDigital/OD2"]),            # olcum ucu (:9396/metrics) uygulama portu sayilmaz; #308 yanlis portu sahte basari verdi
    ("#834", "ce89317", ["davefx/clipboardwire"]),         # kendi TLS sertifikasini ureten (yalniz TLS konusan) sunucuya https de sorulur
    # Madde 10bz: #835 (yonetici, cd91b17) commit govdesinin "Neden" satirindan
    ("#835", "cd91b17", ["hononeko/miru"]),                # Gradle kapanis ozeti eksik ayar satirini gizlemez; son 25 satirin disindaki AUTH_SESSION_SECRET sikayeti okunur
    # Madde 10ca: #836/#837 (yonetici, 2667a2c) commit govdesinin "Neden" ve "Ayni sinirda kesilmis son kayitlar" satirlarindan
    ("#836", "2667a2c", ["OregonDigital/OD2", "baotoq/micro-commerce", "capell-app/capell", "intelligentwolf/WolfStack",
                         "geoserver/geoserver-cloud"]),  # dongu urunun verdigi ek bekleme sozunu (en cok N sn daha) tutar
    ("#837", "2667a2c", ["OregonDigital/OD2"]),            # sabirli istek beklerken yeni saglik istegi yigilmaz (Rails baglanti havuzu doldu)
    # Madde 10cb: #838 (yonetici, d6b739b) commit govdesinin "Neden" satirindan
    ("#838", "d6b739b", ["OregonDigital/OD2"]),            # ilk sayfasini hazirlayan sunucunun baglantisi kabul edilmis tek istegi en cok 600 sn beklenir (OD2 2667a2c)
    # Madde 10cb: #839 (yonetici, 341e0af) commit govdesinin "Neden" satirindan
    ("#839", "341e0af", ["capell-app/capell"]),            # HTTP 5xx sayfasinin soyledigi neden gunluge yazilir (karar degismez)
    # Madde 10cc: #825/#826 (bu is, add31a1 ve aa918bb) commit govdelerinin "Why" satirlarindan
    ("#825", "add31a1", ["OregonDigital/OD2"]),            # istenen konteyner portunu dinleyen uygulama ve yan uc (metrics) satiri listens_elsewhere sayilmaz (yalniz etiket)
    ("#826", "aa918bb", ["baotoq/micro-commerce"]),        # uyarilari hata sayan .NET deposunda NU1901-NU1904 konteynerde yeniden uyari olur (denetim acik)
    # Madde 10cd: #850 (bu is, 409711b) commit govdesinin "Why" satirindan
    ("#850", "409711b", ["OregonDigital/OD2", "yshmarov/moneygun"]),            # saglik yoklamasi yanit gelene kadar tek istek (Rails gelistirme kipi es zamanli ilk istek yarisi)
    # Madde 10ce: #787 ve #840 (yonetici, b9bd334) commit govdesinden; ikisi ayni commit'te
    ("#787", "b9bd334", ["OregonDigital/OD2", "capell-app/capell", "geoserver/geoserver-cloud", "baotoq/micro-commerce",
                         "euanwm/OpenWeightlifting"]),  # cok dosyali depoda kaynak kapsayici birimine klonlanir (bagli klasor okuma yavasligi)
    ("#840", "b9bd334", ["geoserver/geoserver-cloud"]),    # derleme siniri #836 ek izlemesinden sonra toplamdan sayilir (45 dk bastan sayilmaz)
    # Madde 10cf: #841 (yonetici, 652ae05) commit govdesinin "Kural" satirindan
    ("#841", "652ae05", ["geoserver/geoserver-cloud"]),    # onizleme ozelligiyle derlenen Java projesi calisirken JAVA_TOOL_OPTIONS=--enable-preview alir
    # Madde 10cf: #842 (yonetici, 00cd360) commit govdesinden
    ("#842", "00cd360", ["rajadilipkolli/spring-boot-microservices-series-v2"]),    # Maven derlemesi failsafe tumlestirme testlerini de atlar (-DskipITs)
    # Madde 10cg: #843 (yonetici, 4da253c) commit govdesinden
    ("#843", "4da253c", ["simonneutert/sinatras-skeleton"]),    # ornek sir sablonun istedigi uzunluktan kisaysa rastgele uretilir (rack-session >=64)
    # Madde 10cg: #844 (yonetici, ae57e69) commit govdesinden
    ("#844", "ae57e69", ["qarax/qarax"]),    # README'deki yerel sertifika betigi kapsayicida kosulur (anahtar ana makineye yazilmaz)
    # Madde 10cg: #845 ve #846 (yonetici) commit govdelerinden
    ("#845", "b1f95c3", ["qarax/qarax"]),    # configuration/base.yaml duzenindeki veritabani yan servis olur
    ("#846", "9b88fc8", ["qarax/qarax"]),    # 'Starting server on 0.0.0.0:P' satiri da uygulamanin portudur
    # Madde 10ch: #847 (yonetici, 8187493) commit govdesinden
    ("#847", "8187493", ["euanwm/OpenWeightlifting"]),    # kaynak birimi Go ve alt klasordeki servisler icin de (go:embed binlerce CSV, bagli klasorde bellek hatasi)
    # Madde 10ch: #848 (yonetici, 64b28f2) commit govdesinden
    ("#848", "64b28f2", ["euanwm/OpenWeightlifting"]),    # kok klasorden servise kopyalanan veri birimde yeniden uretilir (22.301 CSV)
    # Madde 10ci: #860 ve #862 (ofis, kalan-32.md); #861 icin kural yazilmadi (#613 hatayi zaten kapsiyor)
    ("#860", "16fcbb8", ["shipkeepdev/shipkeep"]),    # engines hem alt hem ust sinir yazarsa ve yerel major disindaysa, araligi karsilayan en yuksek major (e056811: tek tarafli `<20` degil, pencere sart)
    ("#862", "f125190", ["openwaka/openwaka"]),    # hata satirinin adlandirdigi `Run <arac> build` bir kez kosulur, sonra yalniz baslatma yeniden denenir
    # Madde 10cj: #827, #863 ve #864 (ofis, kalan-32.md)
    ("#827", "40b11cf", ["capell-app/capell"]),    # testbench.yaml `migrations:` bildirir ama build sqlite/goc kurmaz: sunucudan once create-sqlite-db + migrate --force (SchemaProbeFailedException)
    ("#863", "9b4ecb8", ["plotwist-app/plotwist"]),    # uygulamanin createEnv semasi: min(N) kendi sirri rastgele, zorunlu *_API_URL calisma alanindaki kendi arka ucun PORT'undan
    ("#864", "9265f66", ["shipkeepdev/shipkeep"]),    # kapsayicida `docker compose up` adimi, port yan servisimizde varsa bos gecilir (docker kapsayicida yok)
    # Madde 10ck: #852 (WolfStack, b3a5fce) commit govdesinden
    ("#852", "b3a5fce", ["intelligentwolf/WolfStack"]),    # rustc bellekten oldurulunce tek isle surdurme kurali `Caused by` satirindaki SIGKILL imzasini da tanir
    # Madde 10ck: #867 (besidka, yalniz etiket); #865 ve #866 icin kural yazilmadi (kesin satir: insan girdisi)
    ("#867", "66de749", ["besidka/besidka"]),    # Docker olmayan kosuda istenen portu bildiren banner (`Local: http://localhost:N/`) listens_elsewhere sayilmaz (yalniz etiket)
    # Madde 10ck: #853 ve #854 (yonetici, openwaka ve capell) commit govdelerinden
    ("#853", "0162659", ["openwaka/openwaka"]),    # compose'un DOCKER_HOST'u ve adli birim yollari yerel surece verilmez (yalniz kapsayicida anlamli)
    ("#854", "1ae2a95", ["capell-app/capell"]),    # veritabani surucusu (DB_CONNECTION) yalniz docker-compose.yml'deyse oradan okunur, imaja pdo_mysql secilir
    ("#868", "3067b38", ["shipkeepdev/shipkeep"]),    # yerel MIGRATION_DATABASE_URL farkli kullanici bildiriyorsa postgres yan servisi o sahip rolle kurulur (prisma migrate P1010)
    # Madde 10cm: RULES disi kalmis #849, #851, #855, #856 (yonetici); kanit repolari commit govdelerinin ilk satirlarindan
    ("#849", "3d5efa0", ["Mukosame/Anime2Sketch"]),    # Google Drive buyuk dosya onay sayfasinda dusen indirme bir kez onayli adresten denenir
    ("#851", "3683f1f", ["openstax/openstax-cms"]),    # vector uzantisini kuran depoya pgvector imaji verilir
    ("#855", "812aa37", ["intelligentwolf/WolfStack"]),    # systemd disinda --foreground isteyen sunucu o secenekle bir kez yeniden denenir (3067b38 kosusu: yardim metni ile cikti)
    ("#856", "cd77dd7", ["openwaka/openwaka"]),    # spawn yonlendirmesi util.promisify.custom sonucunu korur (eve derlemesi JSON.parse(undefined))
    # Madde 10cn: kalan-32 KURAL adaylari (olcum bekliyor)
    ("#869", "d9e830c", ["oekazuma/svelte-meta-tags"]),    # svelte-package ciktisi dist/*.svelte kaynak sayilmaz; derlenmemis kardes paketin `package` betigi dev'den once kosar
    ("#870", "7dfa43a", ["KunMoe/kun-galgame-forum"]),    # dev betigi `air` (Go araci) olan calisma alani uyesi `go run <main paketi>` ile calisir, web ayri
    ("#871", "bf8f16b", ["plotwist-app/plotwist"]),    # arka uc uyesi Redis istemcisi bildiriyorsa, env ornegi uyede de olsa atilabilir yerel Redis yan servisi verilir
    # Madde 10co: RULES disi kalmis #857 (yonetici) ve kalan-32 ofis satirindan #872 (olcum bekliyor)
    ("#857", "e048d28", ["besidka/besidka"]),    # Node yigin sinirinda (Reached heap limit, cikis 134) dusen komut 1,5 kat sinirla bir kez yeniden denenir
    ("#872", "608115c", ["ugochukwudev/Node-API-LOGS"]),    # start = `node <main>` ve main kaynagi (goreli iceri aktardiklariyla) sunucu acmiyorsa paket kitaplik (kapsam disi)
    # Madde 10cp: kalan-32 ofis satiri aozorasearch (olcum bekliyor)
    ("#873", "62aa2dd", ["myokoym/aozorasearch"]),    # Gemfile.lock'ta yerel uzantili gem (rroonga) varsa konteynere libgroonga-dev kurulur (groonga >= 12.0.2 bulunamadi, cbbe641.log:190-194)
    # Madde 10cq: RULES disi kalmis #858 (yonetici; Cerea 62aa2dd olcumunden)
    ("#858", "6c1296a", ["paoloviviani/Cerea"]),    # `paraglide-js compile` betigi Vite acilmadan once calistirilir (eklenti ~9500 dosyayi izleyici acikken yaziyordu, port 540 sn acilmadi)
    # Madde 10cq: nextmoe-infra (kok betik `bash <dosya>.sh` + docker compose)
    ("#874", "27bb0ac", ["next-moe/nextmoe-infra"]),    # kapsayicida docker yok: kok betik compose isteyen bash dosyasiysa uye uygulama `pnpm --filter <paket> run <betik>` ile dogrudan acilir (62aa2dd.log:387-394)
    # Madde 10cr: RULES disi kalmis #857 devami (7b38ce7)
    ("#857b", "7b38ce7", ["besidka/besidka"]),    # Node yigin siniri yalniz bos bellek yeni sinirin 2,5 katindan fazlaysa artirilir (e048d28 kosusu takas dosyasiyla C: diskini doldurdu)
    # Madde 10cs: kokte manage.py olmayan pakette example/ projesinin README sunucu komutu
    ("#875", "ef958e7", ["dj-bolt/django-bolt"]),    # README'de belgelenen `manage.py runbolt --port N` komutu kullanilir (kayit 1890 generic_python/unknown, komutsuz)
    # Madde 10ct: #876 (rapor araci, kapanista kullanilir; repo kurali degil)
    ("#876", "a153dad", []),    # report.py: statik hariç oran, statik oran/sayı ve kaynagı kapatılmış repo satırları (STATIC_FRAMEWORKS tek sabit)
    # Madde 10cv: yonetici Fix'leri #859-#884 (commit govdelerinden). #860 numarasi iki kez kullanildi (Node engines 16fcbb8, .NET 66ba566): ikincisi #860b
    ("#859", "d1709b9", ["dj-bolt/django-bolt"]),    # ornek projenin ice aktardigi [tool.uv.workspace] uyesi (bolt-mcp) pip install . komutuna eklenir
    ("#860b", "66ba566", ["EdiWang/Moonglade"]),    # .NET baglanti dizesindeki compose yan servis adi (Host=database) yerel surecte 127.0.0.1 olur, tasinan port izlenir
    ("#877", "6728e48", ["techtrainer20/hugging_face_code_AI"]),    # kurulu paketin icinde surum uyumsuzlugunda paketler commit tarihine cekilir (92fbbb4: sabit surumlerin PyPI yayin gunu, 671ec27: --reinstall)
    ("#880", "957d778", ["coredns/coredns.io"]),    # bos .git klasoru klon degildir (yeniden adlandirilir), dongu noktali adlar uzun yol onekiyle silinir
    ("#881", "5164c4f", ["go-eagle/eagle"]),    # baslangic betigi hata verip kapanan veritabani bir kez yeniden baslatilir (ERROR 1396)
    ("#882", "76138dd", ["iqasport/referee_hub"]),    # node_modules yoksa kuran derlemeye bos birim baglanmaz; kesilen birim adina ozet eklenir (bin/obj cakismasi)
    ("#883", "6e808fa", ["go-eagle/eagle"]),    # MySQL baslangic betigi imajin actigi hesaplarla catismaz (IF NOT EXISTS, ortamin parolasi)
    ("#884", "715b5ee", ["nuxt-content/docus"]),    # --extends ile baglanan Nuxt katmaninin tsconfig'i once uretilir (#309 kurali katmanlara genisletildi)
    # Madde 10cx: yonetici Fix'leri #890-#892 (d74b9b4 govdesi)
    ("#890", "d74b9b4", ["code4romania/redirectioneaza"]),    # APEX_DOMAIN=localhost:8080 kosunun portuna cevrilir; olcum kullaniciya verilen localhost adresini de dener
    ("#891", "d74b9b4", ["ItsPatrq/minimal-categorized"]),    # _config.yml baseurl yerelde uygulanmaz (--baseurl=), site kokte acilir
    ("#892", "d74b9b4", ["damienbod/AngularWebpackVisualStudio"]),    # arayuz derlemesi node-sass surumunun destekledigi Node ile kosar
    # Madde 10cx: 3xx basarilarinda yonlendirme hedefinin kodu log'a yazilir (hedef kodu 8 kayitta yoktu, leftovers 10cw)
    ("#893", "6729ecf", ["geoserver/geoserver-cloud", "kanishka-linux/reminiscence", "letsrevel/revel-backend", "lylo/pagecord",
                     "mCaptcha/mCaptcha", "ossf/best-practices-badge", "reviactyl/panel", "una-ui/una-ui"]),    # `[HEALTH] redirect <kok> -> <yol> -> <kod>`; yayimlanmamis/dis hedefe istek atilmaz
    # Madde 10cy: kok 404 olan basarilarda uygulamanin kaynakta bildirdigi rota sorulur (yalniz kanit)
    ("#894", "8828abf", ["davefx/clipboardwire", "Nerimity/nerimity-server", "rajadilipkolli/spring-boot-microservices-series-v2",
                     "rim-platform/rim-server", "uozi-tech/cosy", "usetrmnl/kuroshiro"]),    # `[HEALTH] root 404 -> <rota> -> <kod>`; `alt_route` alani, olcut ayni
    # Madde 10cz: yonetici Fix'leri #895 (TLS) ve #896 (noktasiz klon yolu)
    ("#895", "faf8465", ["snowmerak/dbsc-go", "davefx/clipboardwire"]),    # yalniz TLS konusan sunucunun adresi https ile verilir (basari satiri, onizleme, kok olcumu)
    ("#896", "c01434b", ["h4harsimran/streambridge"]),    # klon yolunda noktali klasor yok: Express 5 sendFile gizli yolu 404 yapiyordu; denemeler ~/repo-runner-trials/trial-ws
    # Madde 10cz: #896'nin urun tarafi: yeni klonlar her zaman noktasiz koke, eski kok yalniz acilir
    ("#897", "8971df7", ["h4harsimran/streambridge"]),    # varsayilan kok ~/repo-runner-workspaces (REPO_RUNNER_WORKSPACE_DIR ile degisir); dolu eski kok tasinmaz, arama yolu
    # Madde 10db: yonetici Fix'i #900 (e243102)
    ("#900", "e243102", ["reviactyl/panel"]),    # kendi adresi yer tutucu (APP_URL=http://panel.example.com) ise kosunun adresine cevrilir; kok artik var olmayan siteye 302 vermez
    ("#902", "9a989d3", ["reviactyl/panel", "lylo/pagecord"]),    # kok 3xx dis host/yayimlanmamis porta gidiyorsa kayda `redirect_external=host:port`; yalniz kanit, olcut ve oran ayni, report.py ayri sayim satiri
    # Madde 10dc: uygulamanin kodda sabit kendi-adres portu (Rails development.rb default_url_options) bossa ana makine portu o olur
    ("#901", "fa14d29", ["lylo/pagecord"]),    # kok 302 -> http://localhost:3000 iken kosu 8308; sabit port bossa kosu orada acilir, doluysa eski port + tek [PORT] satiri
    # Madde 10dd: yonetici Fix'i #903 (6bdd96a, 06:02 notu)
    ("#903", "6bdd96a", ["lylo/pagecord"]),    # dis yonlendirmede 127.0.0.1 yaninda localhost adresi de sorulur; pagecord 127.0.0.1'i ozel alan adi sanip localhost:3000'e yolluyordu
    # Madde 10dg: bildirilmemis dogrudan ice aktarim ayni adli dagitim olarak kurulur
    ("#905", "a3b9163", ["shlokchorge/Fine-Tuning-QWEN2vl"]),
    # Madde 10dh: #905'in 06:45 yonetici sinirina uyumu (tablo disi ad kurulmaz, yalniz oneri)
    ("#906", "cdfee33", ["shlokchorge/Fine-Tuning-QWEN2vl"]),    # keyfi ayni adli pip kaldirildi; yalniz elle dogrulanmis COMMON_IMPORT_TO_PIP (editdistance dahil) tek ek turda kurulur, her paket icin 'depo bu paketi bildirmemis, eklendi' logu
    # Madde 10di: kok-404 rota kanitina Go router group oneki
    ("#907", "b17cc08", ["uozi-tech/cosy"]),    # `g := r.Group("/api")` + `g.GET("/x")` ic ice dahil birlestirilir; yalniz alt_route kanit alani, olcut ayni
    # Madde 10dj: raporda kok-404 basari kanit satirlari
    ("#908", "983148d", ["uozi-tech/cosy"]),    # tools/trials/report.py root_404_rows: tum kok portlari 404 olan basarilar, alt_route dogrulandi / supheli ayri sayim; olcut ve oranlar ayni
    # Madde 10dk: Maven aktarim/TLS hatasi BUILD FAILURE golgesinden cikar
    ("#909", "8ddc8eb", ["openanalytics/shinyproxy"]),    # classify PATTERNS env_network: Remote host terminated the handshake + Could not transfer artifact; ust sinif ortam, olcut ayni
    # Madde 10dl: yonetici Fix #910 (leftovers 07:34 notu)
    ("#910", "9b083c7", ["geoserver/geoserver-cloud"]),    # maven_build: yanit vermeyen indirme baglantisi 60 sn sonra birakilir; sure siniri ve olcut ayni
    ("#911", "128a13e", ["letsrevel/revel-backend"]),    # django: GeoDjango + ana makinede GDAL yok -> ana makine pip atlanir, dogrudan #462 konteyneri; sure siniri ve olcut ayni
    # Madde 10de: #904a (bcba1fb)
    ("#904a", "bcba1fb", ["opennavo/OpenNavo"]),    # ops/ altindaki dev compose ve cok asamali build hedefleri gorunur
    # Madde 10dn: #916a/#916b (#914 ve #915 baska kurallarda dolu)
    ("#916a", "fb1b62b", ["opennavo/OpenNavo"]),    # on yuz API adresi nuxt runtimeConfig / vite proxy / .env.example'dan da okunur; tek port ve compose eslemesi ayni
    ("#916b", "4a662ab", ["opennavo/OpenNavo"]),    # compose P'yi yayimlamiyorsa tek HTTP dinleyen Go modulu arka uc; yalniz baslatma, goc/tohum yok
    # Madde 10do: Go arka ucun kendi cmd/migrate (+cmd/seed) paketleri API'den once, deponun kendi cagrisindaki argumanlarla
    ("#917", "b6d5191", ["opennavo/OpenNavo"]),    # .env.example yerel adresleri pod portlarina cevrilir; disari adres ya da cagri yoksa komutlar ayni
    ("#918", "4f163ab", ["letsrevel/revel-backend", "manyfold3d/manyfold", "geoserver/geoserver-cloud"]),    # [PHASE] asama isaretleri; yalniz olcum, davranis ayni
    ("#919", "b8cd11f", ["serveroshq/panel"]),    # her kosunun gunlugu kendi log_path'inde (ayni repo+commit tekrarinda ezilmez); yalniz kanit korunumu, davranis ayni
    # Madde 10eb: yonetici commit'leri #920/#921/#923/#925 (git log ile dogrulandi; repolar commit govdelerinden)
    ("#920", "548b1fd", ["Crossmint/crossmint-sdk"]),    # npm aynasi 401'inde kilitli surumler korunur
    ("#921", "899a52e", ["ChurtLabs/FlintTrade"]),    # kopyalanmamis depo dosyasi gecici Dockerfile kopyasina eklenir (gercek kod commit; ce2c28b belge commit idi)
    ("#923", "d875a8e", ["Crossmint/crossmint-sdk"]),    # donan pnpm indirmesi kesilip yinelenir, stop agaci kapatir
    ("#925", "a67aa52", ["ChurtLabs/FlintTrade"]),    # README kaynak yolunda Rust isteyen depoya rustup kurulur
    ("#922", "c9500ce", ["ChurtLabs/FlintTrade"]),    # Dockerfile yolu deponun hatasiyla dusunce README kaynak yolu (tek deneme, 127.0.0.1); tetiklenen baska repo yok: shopasource make, vivliostyle/netpulse baslik ya da dizi yok
    ("#924", "fe1dda8", ["ChurtLabs/FlintTrade", "paoloviviani/Cerea"]),    # classify: exec-not-found+127 -> module_not_found; .env.example'da degersiz "X not set" -> missing_env_or_secret; yalniz etiket, davranis ayni
    ("#926", "d51e756", []),    # report.py: >900 sn suren basarilar ayri kanit satiri (slow_success_rows); yalniz rapor, davranis ve oranlar ayni; belirli repo yok
    ("#927", "47a46b4", ["Crossmint/crossmint-sdk"]),    # bellege sigmayan tsup zincirinde (dev ile biter, yigin > RAM/2) tip dosyalari (--no-dts) uretilmez; 8192 MB derleme bekcide kesilmisti (L2285)
    ("#928", "e209a5b", []),    # report.py: supheli basarilar (#902/#908/#926) tek kanit tablosu + #918 asama dokumu; yalniz rapor, oranlar ayni; belirli repo yok
    ("#929", "3df7e94", ["ChurtLabs/FlintTrade"]),    # README kaynak yolunda rust-toolchain(.toml) araç zinciri /app'te paralel maturin derlemesinden önce tek ve sıralı kurulur (rustup .partial yarışı, L2286); #929 sonraki boş numaraydı (git log/RULES)
    ("#930", "fc66ff2", []),    # phase_table.py: tek git rev-list --parents ata cizgesi + onbellekli commit cozumu (--closing 44 sn -> ~20 sn, cikti ayni); yalniz arac, davranis ayni; belirli repo yok
    ("#931", "bc648f9", []),    # phase_table.py --closing: 105 ici 'cozuldu' temiz/supheli dokumu (report.suspect_success_rows #928 yeniden kullanildi); kategori/oran/tablo ayni; yalniz arac, belirli repo yok; #931 sonraki bos numaraydi (git log/RULES)
    ("#932", "b30d195", ["ChurtLabs/FlintTrade"]),    # yan servis pod'una katilan uygulamada LoopbackForwarder pod aginda (yalniz uygulamanin kendi cport'lari) + kesin port yedek socat'i degistirir (L2290); #932 sonraki bos numaraydi (git log/RULES)
    ("#933", "45a0408", ["ChurtLabs/FlintTrade"]),    # ic port yonlendiricisi sirayla baslar, kesin (yayimlanan) port kazanir; iki baslatmanin ayni anda imaj indirme yarisi (yonetici 12:04)
    ("#934", "e41d30a", ["blaizio/blaizio"]),    # dotnet: bilesen kitapliginin docs sitesi CLI araci yuzunden elenmez (blaizio yanlis proje Blaizio.Cli, #549 yan etkisi; yonetici 12:07)
    ("#935", "32e297e", ["roundhouse-rb/roundhouse"]),    # rust: libclang kurali #935 olarak yeniden etiketlendi (yonetici 13:15, leftovers.md:1834)
    ("#936", "e6aed83", ["opennavo/OpenNavo"]),    # detector: izlenen monorepo uygulamasi (workspace uyesi) da kardes arka uc kuralindan gecer (#411/#916/#917) + sidecars: yerel build-only imaj atlanir, pull edilmez (L2295 b30d195, 503); #936 sonraki bos numaraydi (git log/RULES)
    ("#937", "e5344bd", ["blaizio/blaizio"]),    # dotnet: .csproj'un bekledigi node_modules konteynerde onceden kurulur (yonetici 13:06, leftovers.md:1824)
    ("#938", "6c96b46", ["ChurtLabs/FlintTrade"]),    # node: corepack'in donan pnpm/yarn indirmesi zaman sinirli, kesilip yinelenir (yonetici 13:11, leftovers.md:1826)
    ("#939", "8ac7054", []),    # phase_table.py --closing --kanit: kanit tablosu 'sonuc' -> bes sonuc baglayici (sonucsuz/celiski/kanit-disi bolumu); yalniz arac, sinif/oran ayni; belirli repo yok
    ("#940", "d387126", ["letsrevel/revel-backend"]),    # docker: pip install . buyuk depoda kapsayicinin kendi diskinde kosar (#787 kurali genisletildi); revel-backend 3a9c62f 13+ dk; canli olcum yoneticide (leftovers.md:1842)
    ("#941", "8c42a25", []),    # phase_table.py --closing --kanit: kanit hucresindeki satir < guncel gecerli satir ise 'eski kanit' listesi; yalniz arac, sinif/oran ayni; belirli repo yok
    ("#943", "b805b7e", ["duyet/glossary-rs"]),    # README yayimlanmis imaj: kaynak derlemesi deponun kendi koduyla dustu ve baska yedek kalmadiysa, sahibi repo sahibi olan imaj son yedek, bir kez (yonetici 13:37, leftovers.md:1849); kayit published_image, report.py ayri satir; canli olcum yok
    ("#944", "636bbfc", []),    # phase_table.py --closing --kanit: 'arac siniri (acik)' ayri kategori, sonucsuz/besli toplam disi; yalniz arac, sinif/oran ayni; belirli repo yok
]


def git(*args: str) -> str:
    """Yalniz salt-okuma git alt komutlari (show, log, rev-list)."""
    if not args or args[0] not in ("show", "log", "rev-list"):
        raise ValueError(f"yalniz git show/log/rev-list izinli: {args}")
    p = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {p.stderr.strip()}")
    return p.stdout


def load_classifier(source: str) -> types.ModuleType:
    """classify.py kaynagini dosyaya yazmadan bellekte yukler."""
    mod = types.ModuleType("classify_at_base")
    exec(compile(source, "classify_at_base", "exec"), mod.__dict__)
    return mod


def last_by_repo(text: str, classifier: types.ModuleType) -> dict[str, dict]:
    """results.jsonl metninin her repo icin son kaydi; basarisizlar verilen siniflandiriciyla siniflanir."""
    last: dict[str, dict] = {}
    for line in text.splitlines():
        try:
            r = json.loads(line)
            r["repo"] = r["repo"].lstrip("\ufeff")
        except (ValueError, KeyError, AttributeError, TypeError):
            continue
        if r.get("harness_note"):
            continue
        if r.get("verdict") == "fail" and r.get("log_tail") is not None:
            r["stage"] = stage_of(r.get("statuses") or [], bool(r.get("timed_out")), r["log_tail"])
            # Fix #213: ham sinif korunur; sure asimi kaydin `timed_out`/`timeout_reason` alanlarinda kalir
            r["class"] = classifier.classify_log(r["log_tail"], r["stage"])
        last[r["repo"].lower()] = r
    return last


def phase_start_set(base: str, classify_ref: str) -> dict[str, tuple[dict, dict]]:
    """Evre basi kumesi: <base> kayitlari + <classify_ref> siniflandiricisi, arac_siniri kalanlar.

    Deger: (eski siniflandiriciyla kayit, guncel siniflandiriciyla ayni kayit). Ilerleme karsilastirmasi
    guncel-guncel yapilir; yoksa siniflandirici surumu farki sahte "farkli sinif" uretir.
    """
    text = git("show", f"{base}:{RESULTS_REL}")
    classifier = load_classifier(git("show", f"{classify_ref}:{CLASSIFY_REL}"))
    old = last_by_repo(text, classifier)
    cur = last_by_repo(text, classify_now)
    return {k: (r, cur[k]) for k, r in old.items()
            if r.get("verdict") == "fail" and counted_superclass(
                r, classifier.superclass, getattr(classifier, "START_SUBCLASSES", ())) == "arac_siniri"}


def read_queue(path: Path) -> list[str]:
    if not path.exists():
        return []
    return [ln.strip().lstrip("\ufeff").lower() for ln in path.read_text(encoding="utf-8-sig").splitlines()
            if ln.strip()]


def read_leftovers(path: Path) -> set[str]:
    if not path.exists():
        return set()
    out = set()
    for ln in path.read_text(encoding="utf-8").splitlines():
        if "|" in ln:
            out.add(ln.split("|", 1)[0].strip().lstrip("\ufeff").lower())
    return out


def state(r: Optional[dict]) -> str:
    if r is None:
        return "kayıt yok"
    if r["verdict"] == "fail":
        return f"{r.get('class')}/{r.get('stage')}"
    return r["verdict"]


def classify_repo(key: str, base_rec: dict, now_rec: Optional[dict], queue: list[str], leftovers: set[str]
                  ) -> tuple[str, str]:
    """(sonuc, ayrinti). Oncelik: cozuldu > kapsam disi > insan girdisi > leftovers > ilerledi > acik; yeniden denenmediyse kuyruk sirasi."""
    newer = now_rec is not None and now_rec.get("at") != base_rec.get("at")
    # error/unknown (klon ya da algilama hatasi, ag kesintisi) gecerli bir yeniden deneme degildir.
    retried = newer and now_rec["verdict"] in ("success", "fail", "out_of_scope")
    invalid = newer and not retried
    if now_rec is not None and retried:
        if now_rec["verdict"] == "success":
            return "çözüldü", ""
        if now_rec["verdict"] == "out_of_scope":
            return "kapsam dışına alındı", ""
    human = now_rec is not None and now_rec["verdict"] == "fail" and counted_superclass(now_rec) == "insan_girdisi"
    if human:
        return "insan girdisi", ""
    if key in leftovers:
        return "leftovers.md'de", ""
    if retried and now_rec is not None:
        lb, la = report.level(base_rec), report.level(now_rec)
        advanced = (la is not None and lb is not None and la > lb) or now_rec.get("class") != base_rec.get("class")
        return ("ilerledi", "") if advanced else ("hâlâ açık", "")
    if key in queue:
        return "henüz yeniden denenmedi", f"kuyrukta #{queue.index(key) + 1}"
    if invalid:
        return "henüz yeniden denenmedi", f"son kayıt {now_rec['verdict']} (klon/algılama hatası), geçersiz deneme"
    # d190a82 ile ayni: kuyruktan cekilmis ama kaydi yok (kosuyor ya da kayit yazilmadi) -> henuz denenmedi.
    return "henüz yeniden denenmedi", "kuyruktan çekildi, kayıt yok"


def closing_category(key: str, base_rec: dict, now_rec: Optional[dict], queue: list[str],
                     leftovers: set[str]) -> str:
    """Tek kategori. Oncelik (ustteki alttakini ezer, deterministik):
    cozuldu > kapsam disina alindi > insan girdisi > leftovers > ilerledi > kuyrukta > hala acik.
    Yani success leftovers'i ezer; leftovers'taki repo kuyrukta olsa da leftovers sayilir.
    Kayit yoksa ya da evre basindan sonra yeni kayit yoksa yalniz leftovers/kuyruk/hala acik uygulanir.
    ilerledi: son kayit basarisiz, sinif evre basindan farkli VE asama seviyesi (report.level) ileride.
    kapsam disi: verdict out_of_scope, ya da framework library/cli, ya da sinif cli_not_server.
    error/unknown (klon/algilama hatasi) gecerli deneme sayilmaz; kayit evre basindaki gibi ele alinir."""
    newer = now_rec is not None and now_rec.get("at") != base_rec.get("at")
    valid = now_rec is not None and newer and now_rec["verdict"] in ("success", "fail", "out_of_scope")
    cur = now_rec if valid else None
    if cur is not None and cur["verdict"] == "success":
        return "çözüldü"
    last = now_rec if now_rec is not None else base_rec
    if (last["verdict"] == "out_of_scope" or last.get("framework") in OUT_OF_SCOPE_FRAMEWORKS
            or last.get("class") in OUT_OF_SCOPE_CLASSES):
        return "kapsam dışına alındı"
    if last["verdict"] == "fail" and counted_superclass(last) == "insan_girdisi":
        return "insan girdisi"
    if key in leftovers:
        return "leftovers"
    if cur is not None:
        lb, la = report.level(base_rec), report.level(cur)
        if cur.get("class") != base_rec.get("class") and la is not None and lb is not None and la > lb:
            return "ilerledi"
    return "kuyrukta" if key in queue else "hâlâ açık"


def human_rate(recs: list[dict]) -> dict:
    """report.render ile ayni insansiz oran formulu (summary/pct/superclass)."""
    s = report.summary(recs)
    last = report.latest(recs)
    human = {k for k, r in last.items() if r["verdict"] == "fail" and counted_superclass(r) == "insan_girdisi"}
    auto = s["tried"] - len(human)
    return {"success": s["success"], "tried": s["tried"], "human": len(human), "auto": auto,
            "pct": report.pct(s["success"], auto)}


def latest_lines(results: Path) -> dict[str, int]:
    """Fix #941: repo -> son GECERLI results.jsonl satir no (1 tabanli); report.load ile ayni suzgec (bozuk satir, harness_note atlanir)."""
    out: dict[str, int] = {}
    for n, line in enumerate(results.read_text(encoding="utf-8").splitlines(), 1):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("harness_note"):
            continue
        out[r["repo"].lstrip("\ufeff").lower()] = n
    return out


def active_value(rec: Optional[dict], commit_ts: float, backend_ts: float) -> str:
    """'evet' / 'hayır' / 'kayıt yok' (kural etkin miydi)."""
    if rec is None or rec.get("at") is None:
        return "kayıt yok"
    return "evet" if rec["at"] > commit_ts and backend_ts > commit_ts else "hayır"


def build(results: Path, queue_path: Path, leftovers_path: Path, base: str, classify_ref: str,
          resolve: Optional[Callable[[str], str]] = None, backend_started: Optional[float] = None,
          commit_time: Optional[Callable[[str], float]] = None) -> dict:
    recs = report.load(results)
    now = report.latest(recs)
    queue, leftovers = read_queue(queue_path), read_leftovers(leftovers_path)
    start = phase_start_set(base, classify_ref)  # key -> (eski sinif, guncel sinif)
    lines = latest_lines(results)
    rows = []
    for key in sorted(start):
        _, base_rec = start[key]
        now_rec = now.get(key)
        outcome, detail = classify_repo(key, base_rec, now_rec, queue, leftovers)
        rec_ = now_rec or base_rec
        at = rec_.get("at")
        rows.append({"repo": rec_["repo"], "key": key, "base": state(base_rec),
                     "now": state(now_rec), "now_line": lines.get(key), "outcome": outcome, "detail": detail,
                     "closing": closing_category(key, base_rec, now_rec, queue, leftovers),
                     "now_at": datetime.fromtimestamp(at).strftime("%H:%M:%S") if at else "-",
                     "fixes": ", ".join(f for f, _, rs in RULES if key in {x.lower() for x in rs}) or "-"})
    outcome_of = {r["key"]: r for r in rows}
    rules = []
    for fix, commit, repos in RULES:
        full = resolve(commit) if resolve else commit
        for repo in repos:
            k = repo.lower()
            if k in outcome_of:
                o = outcome_of[k]
                res = o["outcome"] + (f" ({o['detail']})" if o["detail"] else "")
                res += f"; şimdi {o['now']}"
            else:
                r = now.get(k)
                res = f"evre başı kümesi dışı; şimdi {state(r)}"
                if r and r["verdict"] != "success":
                    res += f" (kuyrukta #{queue.index(k) + 1})" if k in queue else " (kuyrukta yok)"
            row = {"fix": fix, "commit": full, "repo": repo, "result": res}
            if backend_started is not None:
                row["active"] = active_value(now.get(k), (commit_time or commit_epoch)(commit), backend_started)
            rules.append(row)
    # Fix #931: 105 ici 'cozuldu' son kayitlari report.suspect_success_rows'a (#928) gecir; yalniz dokum, kategori/oran ayni
    solved_last = {r["key"]: now[r["key"]] for r in rows if r["closing"] == "çözüldü" and r["key"] in now}
    suspect = {row[0]: row[1] for row in report.suspect_success_rows(solved_last)}
    times = [r["at"] for r in recs if r.get("at")]
    return {"solved_total": sum(1 for r in rows if r["closing"] == "çözüldü"), "suspect_solved": suspect,
            "rows": rows, "counts": Counter(r["outcome"] for r in rows), "rules": rules, "start_n": len(start),
            "rate": human_rate(recs), "records": len(recs), "queue_lines": len(queue),
            "last_at": datetime.fromtimestamp(max(times)) if times else None,
            "queue_order": queue, "with_active": backend_started is not None}


def render(d: dict, base: str, classify_ref: str) -> str:
    out = [f"# Evre kapanış tablosu (taban {base}, sınıflandırıcı {classify_ref})", "",
           f"Evre başı kümesi (arac_siniri): **{d['start_n']}** repo. Kuyruk: {d['queue_lines']} satır. "
           f"Kayıt: {d['records']}. Son kayıt: {d['last_at']:%Y-%m-%d %H:%M:%S}." if d["last_at"] else
           f"Evre başı kümesi: {d['start_n']}.", "", "## Sonuç başına sayı", "", "| sonuç | repo |", "|---|---|"]
    for o in OUTCOMES:
        out.append(f"| {o} | {d['counts'].get(o, 0)} |")
    out.append(f"| **toplam** | {sum(d['counts'].values())} |")
    rt = d["rate"]
    out += ["", f"**İnsansız başarı oranı (son durum):** {rt['pct']} ({rt['success']}/{rt['auto']}); "
            f"çalıştırılan {rt['tried']}, insan girdisi {rt['human']} (report.py ile aynı formül).",
            "", "## Kural → repo → sonuç", ""]
    if d.get("with_active"):
        out += ["| Fix | commit | repo | sonuç | kural etkin miydi |", "|---|---|---|---|---|"]
        out += [f"| {r['fix']} | {r['commit']} | {r['repo']} | {r['result']} | {r['active']} |" for r in d["rules"]]
    else:
        out += ["| Fix | commit | repo | sonuç |", "|---|---|---|---|"]
        out += [f"| {r['fix']} | {r['commit']} | {r['repo']} | {r['result']} |" for r in d["rules"]]
    out += ["", "## Repo tablosu", "", "| repo | evre başı | şimdi | sonuç |", "|---|---|---|---|"]
    out += [f"| {r['repo']} | {r['base']} | {r['now']} | {r['outcome']}"
            f"{' (' + r['detail'] + ')' if r['detail'] else ''} |" for r in d["rows"]]
    return "\n".join(out) + "\n"


# Fix #939: kanit tablosu 'sonuc' degeri -> bes nihai sonuc (deterministik on ek eslemesi; normalize: trim + kucuk harf)
FIVE_OUTCOMES = ("çalışır", "kapsam dışı", "insan girdisi", "ortam", "çalıştırılamaz")
OUTCOME_PREFIXES: dict[str, tuple[str, str]] = {  # on ek -> (sonuc, alt tur; "" = alt tur yok)
    "çalışıyor-tam": ("çalışır", "tam"), "çalışıyor-koşullu": ("çalışır", "koşullu"),
    "çalışıyor-kısmi": ("çalışır", "kısmi"), "çalışır": ("çalışır", ""),
    "kapsam dışı": ("kapsam dışı", ""), "insan girdisi": ("insan girdisi", ""),
    "ortam": ("ortam", ""), "çalıştırılamaz": ("çalıştırılamaz", ""),
}


def map_outcome(raw: str) -> Optional[tuple[str, str]]:
    """Ham 'sonuc' hucresi -> (sonuc, alt tur) ya da None (eslenmez). En uzun on ek, sonrasi harf/rakam/'-' olmamali."""
    v = raw.strip().lower()
    for pre in sorted(OUTCOME_PREFIXES, key=len, reverse=True):
        if v.startswith(pre) and (len(v) == len(pre) or not (v[len(pre)].isalnum() or v[len(pre)] == "-")):
            return OUTCOME_PREFIXES[pre]
    return None


TOOL_LIMIT_PREFIX = "araç sınırı"  # Fix #944: bes sonuctan biri DEGIL; acik kalan arac sinirlari ayri sayilir


def is_tool_limit(raw: str) -> bool:
    """Fix #944: ham 'sonuc' hucresi 'araç sınırı' on ekiyle basliyorsa (sonrasi harf/rakam/'-' degil) acik arac siniri."""
    v = raw.strip().lower()
    pre = TOOL_LIMIT_PREFIX
    return v.startswith(pre) and (len(v) == len(pre) or not (v[len(pre)].isalnum() or v[len(pre)] == "-"))


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def read_kanit(path: Path) -> dict[str, str]:
    """Kanit markdown tablosu: baslik adlarina gore (repo, sonuç) -> {repo.lower(): ham sonuc}. Sutun sirasi/satir no gomulu degil."""
    lines = path.read_text(encoding="utf-8").splitlines()
    for i, ln in enumerate(lines):
        if not ln.lstrip().startswith("|"):
            continue
        head = [h.lower() for h in _cells(ln)]
        if "repo" in head and "sonuç" in head:
            ri, si = head.index("repo"), head.index("sonuç")
            out: dict[str, str] = {}
            for row in lines[i + 1:]:
                if not row.lstrip().startswith("|"):
                    break
                c = _cells(row)
                if set(row.replace("|", "").strip()) <= set("-: ") or len(c) <= max(ri, si):
                    continue
                out[c[ri].lower()] = c[si]
            return out
    raise ValueError(f"kanit tablosu bulunamadi (repo | sonuç basligi): {path}")


def read_kanit_records(path: Path) -> dict[str, str]:
    """Fix #941: kanit tablosu 'son geçerli kayıt' hucresi -> {repo.lower(): ham hucre}; sutun yoksa bos sozluk."""
    lines = path.read_text(encoding="utf-8").splitlines()
    for i, ln in enumerate(lines):
        if not ln.lstrip().startswith("|"):
            continue
        head = [h.lower() for h in _cells(ln)]
        if "repo" in head and "sonuç" in head:
            if "son geçerli kayıt" not in head:
                return {}
            ri, ci = head.index("repo"), head.index("son geçerli kayıt")
            out: dict[str, str] = {}
            for row in lines[i + 1:]:
                if not row.lstrip().startswith("|"):
                    break
                c = _cells(row)
                if set(row.replace("|", "").strip()) <= set("-: ") or len(c) <= max(ri, ci):
                    continue
                out[c[ri].lower()] = c[ci]
            return out
    return {}


_EVIDENCE_LINE = re.compile(r"(?:^|[^A-Za-z0-9])(?:L|satır\s+)(\d+)(?!\d)", re.IGNORECASE)


def evidence_line(cell: str) -> Optional[int]:
    """Hucredeki ilk 'L<n>' / 'satır <n>' -> n; okunamazsa None."""
    m = _EVIDENCE_LINE.search(cell)
    return int(m.group(1)) if m else None


def render_outcome5(rows: list[dict], kanit: dict[str, str], kanit_rec: Optional[dict[str, str]] = None) -> list[str]:
    """'## Beşli sonuç (Fix #939)' bolumu; yalniz rapor, hicbir sinif degismez."""
    mapped: dict[str, tuple[str, str]] = {}
    unresolved, contra, tool_limit = [], [], []
    for r in rows:
        k = r["key"]
        if k not in kanit:
            unresolved.append(f"{r['repo']} (kanıtta yok)")
            continue
        if is_tool_limit(kanit[k]):  # Fix #944: sonuçsuz'a ve beşli toplama girmez
            tool_limit.append(f"{r['repo']} (ham: '{kanit[k]}')")
            if r["closing"] == "çözüldü":
                contra.append(f"{r['repo']}: phase_table çözüldü, kanıt 'araç sınırı (açık)' (ham: '{kanit[k]}')")
            continue
        m = map_outcome(kanit[k])
        if m is None:
            unresolved.append(f"{r['repo']} (ham: '{kanit[k]}')")
            continue
        mapped[k] = m
        if r["closing"] == "çözüldü" and m[0] != "çalışır":
            contra.append(f"{r['repo']}: phase_table çözüldü, kanıt '{m[0]}' (ham: '{kanit[k]}')")
        if m[0] == "çalışır" and r["now"] != "success":
            contra.append(f"{r['repo']}: kanıt çalışır, son geçerli kayıt '{r['now']}' (başarı değil)")
    cnt = Counter(m[0] for m in mapped.values())
    sub = Counter(m[1] for m in mapped.values() if m[0] == "çalışır" and m[1])
    keys = {r["key"] for r in rows}
    extra = [k for k in kanit if k not in keys]
    out = ["", "## Beşli sonuç (Fix #939)", "", "| sonuç | repo |", "|---|---|"]
    out += [f"| {o} | {cnt.get(o, 0)} |" for o in FIVE_OUTCOMES]
    out += [f"| **bağlanan toplam** | {len(mapped)} |", "",
            "- çalışır alt türleri: " + (", ".join(f"{t} {n}" for t, n in sorted(sub.items())) or "yok")
            + f" (alt türsüz: {cnt.get('çalışır', 0) - sum(sub.values())})", "",
            f"- Hâlâ açık (araç sınırı): {len(tool_limit)} (beş sonuçtan biri değildir, bağlanan toplama eklenmez)", "",
            f"### araç sınırı (açık) ({len(tool_limit)})", ""]
    out += [f"- {t}" for t in tool_limit] or ["- yok"]
    out += ["", f"### sonuçsuz ({len(unresolved)})", ""]
    out += [f"- {u}" for u in unresolved] or ["- yok"]
    out += ["", f"### çelişki ({len(contra)}; yalnız rapor, sınıf değişmez)", ""]
    out += [f"- {c}" for c in contra] or ["- yok"]
    out += ["", f"### kanıtta olup kapanış kümesinde olmayan ({len(extra)})", ""]
    out += [f"- {e}" for e in extra] or ["- yok"]
    if kanit_rec is not None:  # Fix #941: yalniz rapor; sinif ve yukaridaki sayimlar degismez
        stale = []
        for r in rows:
            ev, cur = evidence_line(kanit_rec.get(r["key"], "")), r.get("now_line")
            if ev is not None and cur is not None and ev < cur:
                stale.append(f"{r['repo']}: kanıt satırı L{ev}, güncel satır L{cur}")
        out += ["", f"### eski kanıt ({len(stale)}; yalnız rapor, sınıf değişmez)", ""]
        out += [f"- {x}" for x in stale] or ["- yok"]
    return out


def render_closing(d: dict, base: str, classify_ref: str, kanit: Optional[dict[str, str]] = None,
                   kanit_rec: Optional[dict[str, str]] = None) -> str:
    """Madde 9 kapanis ciktisi: kategori sayilari, repo tablosu, insansiz oran karsilastirmasi."""
    counts = Counter(r["closing"] for r in d["rows"])
    out = [f"# Madde 9 kapanış kategorileri (taban {base}, sınıflandırıcı {classify_ref})", "",
           f"Evre başı kümesi (arac_siniri): **{d['start_n']}** repo; kuyruk {d['queue_lines']} satır; "
           f"kayıt {d['records']}.", "", "## Kategori sayıları", "", "| kategori | repo |", "|---|---|"]
    out += [f"| {c} | {counts.get(c, 0)} |" for c in CLOSING]
    out.append(f"| **toplam** | {sum(counts.values())} |")
    rt, b = d["rate"], BASELINE_RATE
    out += ["", "## İnsansız son durum oranı", "",
            f"- Şimdi: **{rt['pct']}** ({rt['success']}/{rt['auto']}); çalıştırılan {rt['tried']}, "
            f"insan girdisi {rt['human']} (report.py ile aynı formül).",
            f"- Evre başı: **{b['pct']}** ({b['success']}/{b['auto']}).",
            f"- Fark: başarı {rt['success'] - b['success']:+d}, payda {rt['auto'] - b['auto']:+d}.",
            "", "## Çözüldü dürüstlük dökümü (Fix #931)", ""]
    sus = d.get("suspect_solved", {})
    total = d.get("solved_total", counts.get("çözüldü", 0))
    out.append(f"- 105 içi 'çözüldü': **{total}**; temiz: **{total - len(sus)}**; şüpheli (oranlara dahil): **{len(sus)}**.")
    if sus:
        out.append("- şüpheli: " + "; ".join(f"{repo} ({why})" for repo, why in sus.items()))
    else:
        out.append("- şüpheli: 0")
    out += ["", "## Repo tablosu", "",
            "| repo | evre başı sınıf | son sınıf | son kayıt saati | kategori | ilgili Fix |", "|---|---|---|---|---|---|"]
    out += [f"| {r['repo']} | {r['base']} | {r['now']} | {r['now_at']} | {r['closing']} | {r['fixes']} |"
            for r in d["rows"]]
    if kanit is not None:
        out += render_outcome5(d["rows"], kanit, kanit_rec)
    return "\n".join(out) + "\n"


_PARENTS: Optional[dict[str, tuple[str, ...]]] = None
_INFO: Optional[dict[str, tuple[str, float]]] = None  # tam sha -> (kisa sha, commit epoch)
_SINGLE: dict[str, tuple[str, float]] = {}


def reset_caches() -> None:
    """Onbellekleri sifirlar (testler git'i degistirdiginde)."""
    global _PARENTS, _INFO
    _PARENTS = _INFO = None
    _SINGLE.clear()
    _LOOKUP.clear()


def parent_map() -> dict[str, tuple[str, ...]]:
    """Fix #930: tek `git rev-list --parents` ile tum ata cizgesi (sha -> ebeveynler), onbellekli."""
    global _PARENTS
    if _PARENTS is None:
        _PARENTS = parse_parents(git("rev-list", "--parents", "--all", "HEAD"))
    return _PARENTS


def parse_parents(text: str) -> dict[str, tuple[str, ...]]:
    out: dict[str, tuple[str, ...]] = {}
    for line in text.splitlines():
        parts = line.split()
        if parts:
            out[parts[0]] = tuple(parts[1:])
    return out


def full_sha(prefix: str, parents: dict[str, tuple[str, ...]]) -> Optional[str]:
    """Hex onekten tek tam sha; bilinmeyen/belirsiz/gecersiz -> None."""
    p = prefix.strip().lower()
    if len(p) < 4 or any(c not in "0123456789abcdef" for c in p):
        return None
    if len(p) == 40:
        return p if p in parents else None
    hits = [h for h in parents if h.startswith(p)]
    return hits[0] if len(hits) == 1 else None


def is_ancestor(ancestor: str, descendant: str, parents: Optional[dict[str, tuple[str, ...]]] = None) -> bool:
    """`git merge-base --is-ancestor A D` ile esdeger (A == D de True); bilinmeyen/gecersiz sha -> False."""
    g = parent_map() if parents is None else parents
    a, d = full_sha(ancestor, g), full_sha(descendant, g)
    if a is None or d is None:
        return False
    seen, stack = {d}, [d]
    while stack:
        cur = stack.pop()
        if cur == a:
            return True
        for par in g.get(cur, ()):
            if par not in seen:
                seen.add(par)
                stack.append(par)
    return False


def _load_info() -> dict[str, tuple[str, float]]:
    """RULES commit'lerinin kisa sha + zamani tek `git log --no-walk` ile (yeni alt surec sayisi sabit)."""
    global _INFO
    if _INFO is None:
        g = parent_map()
        fulls = list(dict.fromkeys(f for f in (full_sha(c, g) for _, c, _ in RULES) if f))
        _INFO = {}
        if fulls:
            for line in git("log", "--no-walk=unsorted", "--format=%H %h %ct", *fulls).splitlines():
                h, short, ct = line.split()
                _INFO[h] = (short, float(ct))
    return _INFO


_LOOKUP: dict[str, Optional[tuple[str, float]]] = {}


def _lookup(prefix: str) -> Optional[tuple[str, float]]:
    if prefix not in _LOOKUP:
        full = full_sha(prefix, parent_map())
        _LOOKUP[prefix] = _load_info().get(full) if full else None
    return _LOOKUP[prefix]


def resolve_commit(prefix: str) -> str:
    hit = _lookup(prefix)
    if hit:
        return hit[0]
    if prefix not in _SINGLE:  # grafikte yok: eski tekli yol (onbellekli)
        try:
            _SINGLE[prefix] = (git("log", "-1", "--format=%h", prefix).strip() or prefix, 0.0)
        except RuntimeError:
            _SINGLE[prefix] = (prefix, 0.0)
    return _SINGLE[prefix][0]


def commit_epoch(prefix: str) -> float:
    """Commit zamani (epoch sn), yalniz git log."""
    hit = _lookup(prefix)
    if hit:
        return hit[1]
    return float(git("log", "-1", "--format=%ct", prefix).strip())


def main(argv: Optional[list[str]] = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", type=Path, default=DATA / "results.jsonl")
    ap.add_argument("--queue", type=Path, default=DATA / "queue.txt")
    ap.add_argument("--leftovers", type=Path, default=DATA / "leftovers.md")
    ap.add_argument("--base", default="363ce7c", help="evre basi commit (results.jsonl bu commit'ten okunur)")
    ap.add_argument("--classify-ref", default=None, help="eski siniflandirici surumu (varsayilan <base>^)")
    ap.add_argument("--backend-started", default=None, metavar="ISO",
                    help="dongu backend'inin baslama zamani; verilirse kural->repo tablosuna etkinlik sutunu eklenir")
    ap.add_argument("--closing", action="store_true", help="Madde 9 kapanis kategorileri (yalniz stdout)")
    ap.add_argument("--kanit", type=Path, default=None,
                    help="kanit tablosu (markdown); --closing ciktisina bes sonuc baglayici bolumu ekler (Fix #939)")
    a = ap.parse_args(argv)
    started = datetime.fromisoformat(a.backend_started).timestamp() if a.backend_started else None
    cref = a.classify_ref or f"{a.base}^"
    d = build(a.results, a.queue, a.leftovers, a.base, cref, resolve_commit, backend_started=started)
    if a.closing:
        print(render_closing(d, a.base, cref, read_kanit(a.kanit) if a.kanit else None,
                             read_kanit_records(a.kanit) if a.kanit else None))
    else:
        print(render(d, a.base, cref))
    return 0


if __name__ == "__main__":
    sys.exit(main())
