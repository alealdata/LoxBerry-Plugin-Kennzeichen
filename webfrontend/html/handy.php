<?php
// Page for a phone: handy.php?k=<key of this phone>. No LoxBerry login, the key is the permission (Einstellungen > Handys).
// p=test: test of the headlight flash; p=app: description of the page for the home screen
require_once "loxberry_system.php";
require_once LBPHTMLAUTHDIR . "/common.php";
ini_set('display_errors', '0');
header('Cache-Control: no-store');
header('Referrer-Policy: no-referrer');                         // the key is part of the address
header('X-Robots-Tag: noindex');
header("Content-Security-Policy: frame-ancestors 'none'");
$phone = kz_updating() ? null : kz_phone(kz_config(), isset($_GET['k']) ? $_GET['k'] : '');
$p = isset($_GET['p']) && is_string($_GET['p']) ? $_GET['p'] : '';
$js = JSON_HEX_TAG | JSON_HEX_AMP | JSON_UNESCAPED_SLASHES;
if ($p === 'app') {
    if (!$phone) { http_response_code(403); exit; }
    header('Content-Type: application/manifest+json; charset=utf-8');
    $icons = array();
    foreach (array(180, 512) as $n) $icons[] = array('src' => "handy-$n.png", 'sizes' => "{$n}x$n", 'type' => 'image/png');
    echo json_encode(array('name' => 'Meine Autos', 'short_name' => 'Meine Autos', 'lang' => 'de', 'display' => 'standalone', 'start_url' => 'handy.php?k=' . $phone['key'], 'scope' => './', 'background_color' => '#1f2a36', 'theme_color' => '#1f2a36', 'icons' => $icons), $js);
    exit;
}
$test = $p === 'test' && $phone && $phone['test'];
$css = function ($f) { return '<style>' . file_get_contents(LBPHTMLAUTHDIR . '/' . $f) . "</style>\n"; };      // that folder needs a login
if (!$phone) http_response_code(kz_updating() ? 503 : 403);
?>
<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title><?= $test ? 'Lichthupe testen' : 'Meine Autos' ?></title>
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Meine Autos">
<meta name="theme-color" content="#f2f4f6" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#11171d" media="(prefers-color-scheme: dark)">
<link rel="icon" href="handy-180.png">
<link rel="apple-touch-icon" href="handy-180.png">
<?php if ($phone): ?><link rel="manifest" href="handy.php?p=app&amp;k=<?= h($phone['key']) ?>">
<?php endif; ?>
<?= $css('ui.css') . $css('lichthupe.css') ?>
<link rel="stylesheet" href="handy.css?v=<?= h(@filemtime(__DIR__ . '/handy.css')) ?>">
</head>
<body>
<?php if (!$phone): ?>
<main id="kz-app"><h1>Meine Autos</h1><div class="kz-alert"><?= kz_updating() ? 'Das Plugin wird gerade aktualisiert. Bitte in ein paar Minuten noch einmal öffnen.' : 'Dieser Link gilt nicht oder wurde gesperrt. Lass dir im Plugin unter „Einstellungen“, „Handys“ einen neuen QR-Code zeigen.' ?></div></main>
<?php else: ?>
<main id="kz-app"><h1><?= $test ? '<a class="m-back" href="handy.php?k=' . h($phone['key']) . '" aria-label="Zurück zu Meine Autos">‹</a> Lichthupe testen' : 'Meine Autos' ?></h1><div id="l-root">Lade …</div></main>
<div id="kz-toast" role="status"></div>
<script>const PHONE = <?= json_encode($phone['key'], $js) ?>;</script>
<?php if ($test): ?><script><?= file_get_contents(LBPHTMLAUTHDIR . '/lichthupe.js') ?></script>
<?php else: ?><script src="handy.js?v=<?= h(@filemtime(__DIR__ . '/handy.js')) ?>"></script>
<?php endif; endif; ?>
</body>
</html>
