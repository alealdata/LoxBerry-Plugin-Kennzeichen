<?php
// Starts a recognition: trigger.php?key=<key>&camera=<id>   (camera alarm server or Loxone virtual output)
// No login, protected by a key. It can only start a recognition; results never leave through this page.
require_once "loxberry_system.php";
ini_set('display_errors', '0');
header('Content-Type: text/plain; charset=utf-8');
header('Cache-Control: no-store');
$cfg = json_decode((string)@file_get_contents(LBPCONFIGDIR . '/kennzeichen.json'), true);
$key = isset($_GET['key']) && is_string($_GET['key']) ? $_GET['key'] : '';
if (!is_array($cfg) || empty($cfg['trigger_key']) || !hash_equals((string)$cfg['trigger_key'], $key)) {
    http_response_code(403);
    echo "Schlüssel falsch\n";
    exit;
}
$cam = isset($_GET['camera']) && is_string($_GET['camera']) ? $_GET['camera'] : '';
$ids = array_column(isset($cfg['cameras']) && is_array($cfg['cameras']) ? $cfg['cameras'] : array(), 'id');
if ($cam === '' && count($ids) === 1) $cam = (string)$ids[0];
if (!in_array($cam, $ids, true) || !preg_match('/^[a-z0-9_]{1,20}$/', $cam)) {
    http_response_code(404);
    echo "Kamera unbekannt\n";
    exit;
}
$dir = (is_dir('/dev/shm') ? '/dev/shm/' . basename(LBPBINDIR) : LBPLOGDIR) . '/queue';        // created by the service
if (!@touch($dir . '/scan.' . $cam)) {
    http_response_code(500);
    echo "Dienst läuft nicht\n";
    exit;
}
echo "ok\n";
