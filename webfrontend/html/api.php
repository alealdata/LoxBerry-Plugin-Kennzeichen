<?php
// Data for the phone page. No LoxBerry login: every call needs the key of a phone that is allowed. Nothing can be set up from here and the
// door is never moved. What goes out is put together here one by one: no addresses, passwords, plates or foreign vehicles
require_once "loxberry_system.php";
require_once LBPHTMLAUTHDIR . "/common.php";
ini_set('display_errors', '0');
header('Cache-Control: no-store');
header('X-Robots-Tag: noindex');

function out($d) {
    header('Content-Type: application/json; charset=utf-8');
    echo json_encode($d, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    exit;
}
function fail($msg, $code = 200) { http_response_code($code); out(array('ok' => false, 'error' => $msg)); }
function picture($p) {
    if (!is_file($p)) { http_response_code(404); exit; }
    header('Content-Type: image/jpeg');
    readfile($p);
    exit;
}

$post = $_SERVER['REQUEST_METHOD'] === 'POST';
$in = $post ? json_decode((string)file_get_contents('php://input', false, null, 0, 4096), true) : $_GET;
if (!is_array($in)) $in = array();
$str = function ($k, $max = 40) use ($in) { return isset($in[$k]) && is_scalar($in[$k]) ? substr((string)$in[$k], 0, $max) : ''; };
if (kz_updating()) out(array('ok' => false, 'updating' => true, 'error' => 'Das Plugin wird gerade aktualisiert'));
$cfg = kz_config();
$me = kz_phone($cfg, $str('k', 64));
if (!$me) fail('Dieser Link gilt nicht oder wurde gesperrt', 403);
if (!empty($cfg['consent']['ask'])) fail('Zuerst im Plugin die Datenschutzerklärung bestätigen');
kz_phone_used($me['id']);

$action = $str('action');
$id = $str('id', 20);
$cam = null;
foreach ($cfg['cameras'] as $c) if ($c['id'] === $id) $cam = $c;
$cars = array_values(array_filter($cfg['vehicles'], function ($v) { return !isset($v['enabled']) || $v['enabled']; }));
$last = $me['pics'] && !$cfg['keep_unknown'];                     // with that switched on, foreign plates are legible in the last picture
if (!$post && !in_array($action, array('event_image', 'image', 'spot_image'), true)) fail('Nur per POST');
$lamp = array('flash_site', 'flash_stop', 'spot_image');
if (in_array($action, $lamp, true) && !$me['test']) fail('Für dieses Handy nicht erlaubt', 403);

switch ($action) {
case 'overview':
    $st = kz_json(KZ_RAM . '/state.json', array());
    $st = isset($st['cameras']) && is_array($st['cameras']) ? $st['cameras'] : array();
    $list = array();
    foreach ($cars as $v) {
        $best = null;                                            // several cameras: here counts more than away, then the latest
        foreach ($st as $s) {
            $p = isset($s['presence'][$v['id']]) ? $s['presence'][$v['id']] : null;
            if (!$p || !isset($p['present'])) continue;
            if (!$best || $p['present'] > $best['present'] || $p['present'] === $best['present'] && $p['since'] > $best['since']) $best = $p;
        }
        $place = $best && $best['present'] && isset($best['place']) && !in_array($best['place'], array('-', 'Grundstück', 'da'), true) ? $best['place'] : ($best && $best['present'] && !empty($best['hidden']) ? 'Garage' : '');
        $list[] = array('id' => $v['id'], 'name' => $v['name'], 'present' => $best ? $best['present'] : null, 'since' => $best ? $best['since'] : 0, 'place' => $place, 'flash' => !empty($v['access']['flash']));
    }
    $pics = array();
    foreach ($cfg['cameras'] as $c) {
        $f = KZ_RAM . '/last_' . $c['id'] . '.jpg';
        $pics[] = array('id' => $c['id'], 'name' => $c['name'], 'ts' => $last && is_file($f) ? filemtime($f) : 0, 'busy' => !empty($st[$c['id']]['values']['busy']));
    }
    out(array('ok' => true, 'now' => time(), 'pics' => $me['pics'], 'hidden' => $me['pics'] && !$last, 'test' => $me['test'], 'running' => kz_daemon('status') === 'running', 'cars' => $list, 'cameras' => $pics,
              'rows' => kz_phone_rows(kz_json(LBPDATADIR . '/journal.json', array()), kz_json(LBPDATADIR . '/wrong.json', array()), $me['pics'])));

case 'get':                                                // for the test of the headlight flash, same shape as in ajax.php
    if (!$me['test']) fail('Für dieses Handy nicht erlaubt', 403);
    $all = kz_json(KZ_RAM . '/state.json', array());
    $st = new stdClass();
    foreach ($cfg['cameras'] as $c) if (isset($all['cameras'][$c['id']])) {
        $s = $all['cameras'][$c['id']];
        $st->{$c['id']} = array('flash' => isset($s['flash']) ? $s['flash'] : null, 'flash_site' => isset($s['flash_site']) ? array_diff_key($s['flash_site'], array('seen' => 1)) : null);
    }
    out(array('ok' => true, 'now' => time(), 'running' => kz_daemon('status') === 'running', 'state' => array('cameras' => $st), 'config' => array(
        'cameras' => array_map(function ($c) { return array('id' => $c['id'], 'name' => $c['name']); }, $cfg['cameras']),
        'vehicles' => array_map(function ($v) {
            $a = isset($v['access']) ? $v['access'] : array();
            return array('id' => $v['id'], 'name' => $v['name'], 'enabled' => true, 'access' => array('flash' => !empty($a['flash']), 'output' => !empty($a['output']), 'close' => !empty($a['close']), 'spot' => !empty($a['spot']), 'mode' => isset($a['mode']) ? $a['mode'] : 'all'));
        }, $cars))));

case 'trigger':
    if (!$me['pics'] && !$me['test']) fail('Für dieses Handy nicht erlaubt', 403);
    if (!$cam) fail('Kamera unbekannt');
    out(kz_cli('trigger', array('camera' => $id), 10));

case 'flash_site':
    $v = null;
    foreach ($cars as $o) if ((int)$o['id'] === (int)$str('vehicle', 8)) $v = $o;
    if (!$cam || !$v) fail('Kamera oder Fahrzeug nicht gefunden');
    if (empty($v['access']['flash'])) fail('Zuerst im Plugin beim Fahrzeug die Lichthupe einschalten');
    out(kz_cli('flash-site', array('camera' => $id, 'values' => (int)$v['id'] . ($str('kind') === 'close' ? ' close' : ' open')), 10));

case 'flash_stop':
    if (!$cam) fail('Kamera unbekannt');
    out(kz_cli('flash-stop', array('camera' => $id), 10));

case 'event_image':
    $n = $str('name');
    if (!$me['pics'] || !preg_match('/^\d{1,12}_[0-9a-f]{8}\.jpg$/D', $n)) { http_response_code(404); exit; }
    foreach (kz_phone_rows(kz_json(LBPDATADIR . '/journal.json', array()), kz_json(LBPDATADIR . '/wrong.json', array()), true) as $r) if (isset($r['pic']) && $r['pic'] === $n) picture(LBPDATADIR . '/pictures/' . $n);
    http_response_code(404);
    exit;

case 'image':
    $kind = $str('kind');
    if (!$cam || !($kind === 'live' ? $me['test'] : $kind === 'last' && $last)) { http_response_code(404); exit; }
    picture(KZ_RAM . "/{$kind}_$id.jpg");

case 'spot_image':
    $n = $id . '_' . (int)$str('vehicle', 8) . '_' . $str('kind') . '_' . $str('light') . '.jpg';
    if (!$cam || !preg_match('/^[a-z0-9_]{1,20}_\d{1,8}_(open|close)_(dark|light|day)\.jpg$/D', $n)) { http_response_code(404); exit; }
    picture(LBPDATADIR . '/spots/' . $n);
}
fail('Unbekannt');
