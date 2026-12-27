"""Calistirilabilir web uygulamasi olmayan algilama sonuclari ve kullaniciya gosterilen nedenleri."""

OUT_OF_SCOPE_REASONS: dict[str, str] = {
    "gae_platform": "Kapsam dışı (gae_platform): Google App Engine platformu yerel sunucu olarak çalıştırılamaz.",
    "library": "Kapsam dışı (library): kütüphane/paket deposu, çalıştırılabilir web sunucusu giriş noktası yok.",
    "cli": "Kapsam dışı (cli): komut satırı aracı, uzun süre dinleyen bir HTTP sunucusu başlatmaz.",
    "browser_extension": "Kapsam dışı (browser_extension): tarayıcı eklentisi, yerel HTTP sunucusu olarak çalıştırılamaz.",
    "desktop": "Kapsam dışı (desktop): masaüstü uygulaması, web portu üzerinden çalıştırılamaz.",
    "native": "Kapsam dışı (native): C/C++ programı veya kütüphanesi, web sunucusu yok.",
    "system_service": "Kapsam dışı (system_service): ana makineye root yetkisiyle kurulan Linux sistem hizmeti (systemd).",
    "kubernetes": "Kapsam dışı (kubernetes): yalnız bir Kubernetes kümesine kurulabiliyor.",
    "no_web_entry": "Web uygulaması bulunamadı: sunucu giriş noktası ya da index.html yok.",
}
