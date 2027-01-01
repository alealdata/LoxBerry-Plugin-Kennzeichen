<?php
// Shared helpers for the web frontend
require_once "loxberry_system.php";

define('KZ_CFG', LBPCONFIGDIR . '/kennzeichen.json');
define('KZ_PY', LBPBINDIR . '/kennzeichen.py');
define('KZ_RAM', (is_dir('/dev/shm') ? '/dev/shm/' . basename(LBPBINDIR) : LBPLOGDIR));
define('KZ_INFO', 1);                 // number of the privacy information; a higher one asks everybody again
define('KZ_SH', LBPBINDIR . '/kennzeichen.sh');

function kz_json($path, $default = array()) {
    for ($i = 0; $i < 5; $i++) {
        $raw = @file_get_contents($path);
        if ($raw === false) return $default;
        $d = json_decode($raw, true);
        if (is_array($d)) return $d;
        usleep(100000);       // file is being replaced right now
    }
    return $default;
}

function kz_config() {
    $cfg = kz_json(KZ_CFG, array());
    $d = array(
        'enabled' => true,
        'mqtt' => array('enabled' => true, 'prefix' => 'kennzeichen'),
        'udp' => array('enabled' => false, 'ms' => '1', 'port' => 7072),
        'trigger_key' => '',
        'recognition' => array('seconds' => 12, 'interval' => 1.0, 'threads' => 3, 'min_hits' => 2, 'min_conf' => 0.85, 'tolerant' => true, 'whole' => true, 'film' => true),
        'hold_seconds' => 10, 'repeat_minutes' => 2, 'keep_unknown' => false,
        'courier' => array('enabled' => true, 'lettering' => true, 'off' => array(), 'own' => array(), 'more' => array()),
        'notify' => array('enabled' => true, 'camera' => true, 'worker' => true, 'waste' => true),
        'pictures' => array('days' => 7), 'journal' => array('days' => 0), 'consent' => array('ask' => false, 'info' => array('ts' => 0), 'plates' => 0, 'unknown' => 0, 'tts' => 0, 'phones' => 0), 'phones' => array('enabled' => false, 'list' => array()), 'waste' => array('enabled' => true, 'place' => '', 'hour' => 18),
        'tts' => array('enabled' => false, 'ms' => '1', 'zones' => array(), 'events' => array(), 'skip' => array(), 'quiet' => array('enabled' => true, 'times' => array(array('days' => array(0, 1, 2, 3, 4, 5, 6), 'from' => '21:00', 'to' => '07:00')))),
        'woist' => array('enabled' => false, 'prefix' => 'woist', 'book' => true, 'drivers' => array()), 'shelly' => array('enabled' => false, 'start' => array()),
        'cameras' => array(), 'vehicles' => array(),
    );
    foreach ($d as $k => $v) {
        if (!isset($cfg[$k])) $cfg[$k] = $v;
        elseif (in_array($k, array('mqtt', 'udp', 'recognition', 'notify', 'courier', 'pictures', 'journal', 'consent', 'waste', 'tts', 'woist', 'shelly', 'phones'), true)) $cfg[$k] = is_array($cfg[$k]) ? array_merge($v, $cfg[$k]) : $v;
        elseif (is_array($v) && !is_array($cfg[$k])) $cfg[$k] = $v;
    }
    if ($cfg['trigger_key'] === '') {
        $cfg['trigger_key'] = bin2hex(random_bytes(12));
        kz_save_config($cfg);
    }
    return $cfg;
}

/* While the plugin is being updated its settings lie in a folder of their own (preupgrade.sh, postupgrade.sh). Without this the page would
   look like a new installation, and what is saved meanwhile would be lost. After half an hour the update has failed: do not lock for ever */
function kz_updating() {
    $dir = LBPDATADIR . '.upgrade';
    clearstatcache();
    return file_exists($dir . '/kennzeichen.json') && time() - (int)@filemtime($dir) < 1800;
}

function kz_save_config($cfg) {
    if (kz_updating()) return false;
    $json = json_encode($cfg, JSON_PRETTY_PRINT | JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    if ($json === false) return false;
    $tmp = KZ_CFG . '.' . getmypid() . '.tmp';
    if (file_put_contents($tmp, $json, LOCK_EX) === false) return false;
    @chmod($tmp, 0600);                 // contains camera passwords
    return rename($tmp, KZ_CFG);
}

function kz_cmd($action, $args = array(), $timeout = 40) {
    setlocale(LC_CTYPE, 'C.UTF-8', 'de_DE.UTF-8', 'en_US.UTF-8');
    $cmd = 'PYTHONUTF8=1 LBHOMEDIR=' . escapeshellarg(LBHOMEDIR) . ' timeout ' . (int)$timeout . ' python3 ' . escapeshellarg(KZ_PY) . ' ' . escapeshellarg($action);
    foreach ($args as $k => $v) $cmd .= ' ' . escapeshellarg('--' . $k . '=' . (string)$v);
    return $cmd;
}

function kz_cli($action, $args = array(), $timeout = 40) {
    $out = shell_exec(kz_cmd($action, $args, $timeout) . ' 2>&1');
    $lines = array_filter(explode("\n", trim((string)$out)));
    $res = json_decode((string)end($lines), true);
    return is_array($res) ? $res : array('ok' => false, 'error' => 'Ungültige Antwort: ' . substr((string)$out, 0, 500));
}

function kz_daemon($action) {
    return trim((string)shell_exec('LBHOMEDIR=' . escapeshellarg(LBHOMEDIR) . ' bash ' . escapeshellarg(KZ_SH) . ' ' . escapeshellarg($action) . ' 2>&1'));
}

// the privacy statement, for the page and for the e-mail
function kz_info($cfg) {
    $days = function ($n, $none) { return $n ? (int)$n . ' Tage' : $none; };
    return strtr((string)@file_get_contents(__DIR__ . '/datenschutz.html'), array('{BILDER}' => $days($cfg['pictures']['days'], 'nicht'), '{PROTOKOLL}' => $days($cfg['journal']['days'], 'ohne Ablauf'),
        '{FREMDE}' => $cfg['keep_unknown'] ? '. <b>Das ist gerade eingeschaltet.</b>' : '.'));
}

// additional areas of a camera: carport, parking place, second garage
/* an area with corners the user has set: "poly", and the rectangle around it. Older settings only have the rectangle. null = invalid */
function kz_shape($r) {
    if (!is_array($r)) return null;
    $ok = function ($n) { return (is_int($n) || is_float($n)) && $n >= 0 && $n <= 1; };
    if (isset($r['poly'])) {
        if (!is_array($r['poly']) || count($r['poly']) < 3 || count($r['poly']) > 40) return null;
        $p = array();
        foreach ($r['poly'] as $q) {
            if (!is_array($q) || !isset($q[0], $q[1]) || !$ok($q[0]) || !$ok($q[1])) return null;
            $p[] = array(round($q[0], 4), round($q[1], 4));
        }
        $x = array_column($p, 0); $y = array_column($p, 1);
        $out = array('x' => min($x), 'y' => min($y), 'w' => round(max($x) - min($x), 4), 'h' => round(max($y) - min($y), 4), 'poly' => $p);
    } else {
        $out = array();
        foreach (array('x', 'y', 'w', 'h') as $k) { if (!isset($r[$k]) || !$ok($r[$k])) return null; $out[$k] = round($r[$k], 4); }
    }
    return $out['w'] >= 0.02 && $out['h'] >= 0.02 ? $out : null;
}

/* lettering of an own vehicle: texts from a list or separated by commas, every text once. Unusable ones are left out */
function kz_words($list) {
    $out = array();
    foreach (is_array($list) ? $list : explode(',', (string)$list) as $w) {
        $w = is_string($w) ? trim(preg_replace('/[\x00-\x1f<>",]+/u', ' ', $w)) : '';
        if (mb_strlen($w) >= 3 && mb_strlen($w) <= 60 && preg_match('/[\p{L}\p{N}]{3}/u', $w)) $out[mb_strtolower($w)] = $w;
    }
    return array_slice(array_values($out), 0, 10);
}

/* how well the recognition works: drives of the own vehicles per week (newest first) and per light. how: plate, soft (hardly legible),
   gone (only noticed that the car is missing), tag (sensor in the car), person (adapter Wo ist?); entries of older versions have none */
// the history: what has driven, the newest first. Own cars from the journal, foreign ones and drives without coming or leaving from the service
function kz_history($events, $journal, $wrong, $most = 50) {
    $rows = array();
    $near = function ($e, $list) { foreach ($list as $x) if ($x['id'] === $e['id'] && abs($x['ts'] - $e['ts']) < 150) return $x; return null; };
    $own = array_values(array_filter($events, function ($e) { return !empty($e['id']) && isset($e['ts']); }));
    foreach ($journal as $e) {
        if (count($rows) >= $most) break;
        if (empty($e['id']) || !isset($e['ts'], $e['event']) || !in_array($e['event'], array('arrived', 'left'), true) || isset($e['k'], $wrong[$e['k']])) continue;
        $e = array_intersect_key($e, array_flip(array('ts', 'camera', 'vehicle', 'id', 'event', 'conf', 'how', 'by', 'plate', 'person', 'way', 'area')));
        if (!isset($e['conf']) && (!isset($e['how']) || $e['how'] === 'plate') && !isset($e['by']) && ($x = $near($e, $own))) $e['conf'] = $x['conf'];
        $rows[] = $e;
    }
    $drives = $rows;
    foreach ($events as $e) {
        if (!isset($e['ts'])) continue;
        if (empty($e['id']) || isset($e['event']) && $e['event'] === 'moved' && !$near($e, $drives)) $rows[] = $e;      // others only stood there
    }
    usort($rows, function ($a, $b) { return $b['ts'] - $a['ts']; });
    return array_slice($rows, 0, $most);
}

function kz_weeks($journal, $wrong, $now, $most = 5) {
    $empty = array('n' => 0, 'plate' => 0, 'soft' => 0, 'gone' => 0, 'tag' => 0, 'person' => 0, 'old' => 0, 'wrong' => 0);
    $first = strtotime('monday this week', $now);
    $weeks = array();
    for ($i = 0; $i < $most; $i++) $weeks[] = array('from' => strtotime("-$i week", $first)) + $empty;
    $light = array('day' => $empty, 'light' => $empty, 'dark' => $empty);
    foreach ($journal as $e) {
        if (empty($e['id']) || !isset($e['ts'], $e['event']) || !in_array($e['event'], array('arrived', 'left'), true) || $e['ts'] > $now) continue;
        $w = 0;
        while ($w < $most && $e['ts'] < $weeks[$w]['from']) $w++;
        if ($w >= $most) continue;
        $how = isset($e['how']) && in_array($e['how'], array('plate', 'soft', 'gone', 'tag', 'person'), true) ? $e['how'] : (isset($e['by']) ? 'tag' : 'old');
        if (!empty($e['plate'])) $how = 'plate';                       // read afterwards in the pictures of the drive
        $keys = array('n', isset($e['k'], $wrong[$e['k']]) ? 'wrong' : $how);
        foreach ($keys as $k) $weeks[$w][$k]++;
        if (isset($e['light'], $light[$e['light']])) foreach ($keys as $k) $light[$e['light']][$k]++;
    }
    while (count($weeks) > 1 && !$weeks[count($weeks) - 1]['n']) array_pop($weeks);
    return array('weeks' => $weeks, 'light' => $light);
}

// settings of the adapters, as they come from the page or from a backup: only what fits
function kz_woist($w) {
    $w = is_array($w) ? $w : array();
    $p = isset($w['prefix']) && is_string($w['prefix']) && strlen($w['prefix']) <= 60 && preg_match('#^[A-Za-z0-9_\-]+(/[A-Za-z0-9_\-]+)*$#D', $w['prefix']) ? $w['prefix'] : 'woist';
    $rows = array();
    foreach (isset($w['drivers']) && is_array($w['drivers']) ? $w['drivers'] : array() as $d) {
        if (!is_array($d) || !isset($d['id']) || !is_int($d['id']) || $d['id'] < 1 || !isset($d['who']) || !is_array($d['who'])) continue;
        $who = array_values(array_unique(array_filter($d['who'], function ($k) { return is_string($k) && preg_match('/^[a-z0-9_]{1,30}$/D', $k); })));
        if ($who) $rows[$d['id']] = array('id' => $d['id'], 'who' => array_slice($who, 0, 10));
    }
    return array('enabled' => !empty($w['enabled']), 'prefix' => $p, 'book' => !isset($w['book']) || !empty($w['book']), 'drivers' => array_slice(array_values($rows), 0, 30));
}
function kz_shelly($s) {
    $rows = array();
    foreach (isset($s['start']) && is_array($s['start']) ? $s['start'] : array() as $x) {
        if (!is_array($x) || !isset($x['topic'], $x['name']) || !is_string($x['topic']) || !is_string($x['name']) || strlen($x['topic']) > 200 || !preg_match('#^[^\s+\#/][^\s+\#]*/[^\s+\#]+$#D', $x['topic'])) continue;
        $name = mb_substr(trim(preg_replace('/[\x00-\x1f<>"]+/u', '', $x['name'])), 0, 60);
        if ($name !== '') $rows[$x['topic']] = array('topic' => $x['topic'], 'name' => $name);
    }
    return array('enabled' => !empty($s['enabled']), 'start' => array_slice(array_values($rows), 0, 10));
}

function kz_areas($list) {
    $out = array();
    foreach (is_array($list) ? $list : array() as $a) {
        if (!is_array($a)) continue;
        $n = isset($a['name']) && is_scalar($a['name']) ? mb_substr(trim(preg_replace('/[\x00-\x1f<>"]+/u', '', (string)$a['name'])), 0, 30) : '';
        $s = kz_shape($a);
        $r = array('id' => isset($a['id']) ? (int)$a['id'] : 0, 'name' => $n, 'kind' => isset($a['kind']) && $a['kind'] === 'garage' ? 'garage' : 'open');
        if ($n === '' || $r['id'] < 1 || !$s || isset($out[$r['id']])) continue;
        $out[$r['id']] = $r + $s;
    }
    return array_slice(array_values($out), 0, 6);
}

// pictures of the places for the headlight flash: all, of one camera or of one vehicle
function kz_spots_clear($camera = '*', $vehicle = '*') {
    foreach (glob(LBPDATADIR . "/spots/{$camera}_{$vehicle}_{open,close}_{dark,light,day}.jpg", GLOB_BRACE) ?: array() as $f) @unlink($f);
    if ($vehicle === '*') foreach (glob(LBPDATADIR . '/seen/*.jpg') ?: array() as $f) @unlink($f);      // lights that did not count
}

/* Phones that may open the page "Meine Autos" without the login of the LoxBerry. Each has a key of its own and can be locked alone.
   pics: photos and the last picture, test: test of the headlight flash with its live picture */
function kz_phones($p) {
    $list = $keys = array();
    foreach (isset($p['list']) && is_array($p['list']) ? $p['list'] : array() as $x) {
        if (!is_array($x) || !isset($x['id'], $x['key'], $x['name']) || !is_int($x['id']) || $x['id'] < 1 || isset($list[$x['id']]) || !is_string($x['key']) || !preg_match('/^[0-9a-f]{32}$/D', $x['key']) || isset($keys[$x['key']])) continue;
        $name = kz_phone_name($x['name']);
        if ($name === '') continue;
        $keys[$x['key']] = true;
        $list[$x['id']] = array('id' => $x['id'], 'name' => $name, 'key' => $x['key'], 'pics' => !empty($x['pics']), 'test' => !empty($x['test']));
    }
    return array('enabled' => !empty($p['enabled']), 'list' => array_slice(array_values($list), 0, 10));
}
function kz_phone_name($s) { return is_string($s) ? mb_substr(trim(preg_replace('/[\x00-\x1f<>"]+/u', '', $s)), 0, 40) : ''; }

// the phone this key belongs to, null = not allowed
function kz_phone($cfg, $key) {
    $me = null;
    if (!is_string($key) || !preg_match('/^[0-9a-f]{32}$/D', $key) || empty($cfg['phones']['enabled']) || empty($cfg['consent']['phones'])) return null;
    foreach ($cfg['phones']['list'] as $p) if (hash_equals($p['key'], $key)) $me = $p;
    return $me;
}
function kz_phone_file($id) { return LBPDATADIR . '/phones/' . (int)$id; }
// when it was used last, at most one write in ten minutes
function kz_phone_used($id) {
    $f = kz_phone_file($id);
    if (file_exists($f) && time() - filemtime($f) < 600) return;
    if (!is_dir(dirname($f))) @mkdir(dirname($f), 0700);
    @touch($f);
}
function kz_phone_link($phone) {
    $port = function_exists('lbwebserverport') ? (int)lbwebserverport() : 80;
    return 'http://' . LBSystem::get_localip() . ($port && $port !== 80 ? ':' . $port : '') . '/plugins/' . basename(LBPHTMLDIR) . '/handy.php?k=' . $phone['key'];
}
// QR code as SVG, '' if the program is missing. The text goes in by stdin, so the key is not in the list of processes
function kz_qr($text) {
    $p = @proc_open('timeout 10 qrencode -t SVG -m 3 -o -', array(array('pipe', 'r'), array('pipe', 'w'), array('file', '/dev/null', 'w')), $io);
    if (!is_resource($p)) return '';
    fwrite($io[0], $text);
    fclose($io[0]);
    $svg = stream_get_contents($io[1]);
    fclose($io[1]);
    return proc_close($p) === 0 ? (string)$svg : '';
}
/* what a phone sees of the journal: drives of the own cars, parcel services and own entries. Foreign vehicles and letterings never */
function kz_phone_rows($journal, $wrong, $pics, $most = 40) {
    $rows = $seen = array();
    foreach ($journal as $e) {
        if (count($rows) >= $most) break;
        if (!isset($e['ts'], $e['event'], $e['vehicle']) || isset($e['k'], $wrong[$e['k']])) continue;
        $own = !empty($e['id']);
        if (!in_array($e['event'], $own ? array('arrived', 'left') : array('stopped', 'delivered', 'passed', 'here', 'gone'), true) || !$own && empty($e['service'])) continue;
        if (in_array($e['event'], array('stopped', 'here'), true) && isset($seen[$e['service']])) continue;      // he has left since, that entry says more
        if (!$own) $seen[$e['service']] = true;
        $r = array('ts' => $e['ts'], 'vehicle' => $e['vehicle'], 'event' => $e['event'], 'category' => !$own && isset($e['category']) && $e['category'] !== $e['vehicle'] ? $e['category'] : '');
        if ($pics && isset($e['pic'])) $r['pic'] = $e['pic'];
        $rows[] = $r;
    }
    return $rows;
}

function h($s) { return htmlspecialchars((string)$s, ENT_QUOTES, 'UTF-8'); }
