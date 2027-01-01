<?php
// Page for the phone: test of the headlight flash while sitting in the car. Without the frame of the LoxBerry, which takes half of a small screen
require_once "common.php";
ini_set('display_errors', '0');
header('Cache-Control: no-store');
?>
<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Lichthupe testen</title>
<link rel="stylesheet" href="ui.css?v=<?= h(@filemtime(__DIR__ . '/ui.css')) ?>">
<link rel="stylesheet" href="lichthupe.css?v=<?= h(@filemtime(__DIR__ . '/lichthupe.css')) ?>">
</head>
<body>
<main id="kz-app"><h1>Lichthupe testen</h1><div id="l-root">Lade …</div></main>
<div id="kz-toast" role="status"></div>
<script>const PHONE = "";</script>
<script src="lichthupe.js?v=<?= h(@filemtime(__DIR__ . '/lichthupe.js')) ?>"></script>
</body>
</html>
