<?php
// JSON endpoint for the web frontend
require_once "common.php";
require_once "sicherung.php";
ini_set('display_errors', '0');

function out($d) {
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store');
    echo json_encode($d, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    exit;
}
function fail($msg) { out(array('ok' => false, 'error' => $msg)); }
function num($v, $min, $max, $name) {
    if (!is_numeric($v) || $v < $min || $v > $max) fail("$name: Wert {$min}–{$max} erwartet");
    return $v + 0;
}
function str_in($a, $k, $max = 200) { return isset($a[$k]) && is_scalar($a[$k]) ? mb_substr(trim((string)$a[$k]), 0, $max) : ''; }
function masked($cfg) {
    foreach ($cfg['cameras'] as &$c) $c['password'] = !empty($c['password']) ? '********' : '';
    unset($c);
    foreach ($cfg['cameras'] as &$c) if (!empty($c['focus']['password'])) $c['focus']['password'] = '********';
    unset($c);
    foreach ($cfg['phones']['list'] as &$p) { unset($p['key']); $p['used'] = (int)@filemtime(kz_phone_file($p['id'])); }      // the link only on request
    unset($p);
    return $cfg;
}
function save($cfg) {
    if (!kz_save_config($cfg)) fail('Einstellungen nicht speicherbar');
    out(array('ok' => true, 'config' => masked($cfg)));
}

// changes only as POST with JSON: another web page cannot send that without asking (CSRF)
$post = $_SERVER['REQUEST_METHOD'] === 'POST' && stripos(isset($_SERVER['CONTENT_TYPE']) ? $_SERVER['CONTENT_TYPE'] : '', 'application/json') === 0;
$in = $post ? json_decode((string)file_get_contents('php://input'), true) : $_GET;
if (!is_array($in)) $in = array();
$action = str_in($in, 'action');
if (!$post && !in_array($action, array('image', 'event_image', 'spot_image', 'seen_image', 'template', 'journal_csv'), true)) fail('Nur per POST');
if (kz_updating()) out(array('ok' => false, 'updating' => true, 'error' => 'Das Plugin wird gerade aktualisiert. Bitte warte, bis das Update fertig ist'));
$cfg = kz_config();

if (!empty($cfg['consent']['ask']) && in_array($action, array('picture', 'try', 'flash_test', 'flash_site', 'trigger', 'discover', 'speech_test', 'onvif_test', 'focus_test', 'focus', 'tune'), true)) fail('Zuerst die Datenschutzerklärung bestätigen');

define('KZ_BEFORE', LBPDATADIR . '/before_restore.json');       // settings before a backup was brought back; for a week
if (file_exists(KZ_BEFORE) && time() - filemtime(KZ_BEFORE) > 7 * 86400) @unlink(KZ_BEFORE);

switch ($action) {
case 'get':
    $mail = kz_json(LBHOMEDIR . '/config/system/mail.json', array());
    $mail = isset($mail['SMTP']) && is_array($mail['SMTP']) ? $mail['SMTP'] : array();       // only whether it is set up, never the data
    out(array('ok' => true, 'info_ok' => !empty($cfg['consent']['info']['ts']) && $cfg['consent']['info']['info_text'] >= KZ_INFO, 'info' => kz_info($cfg), 'config' => masked($cfg), 'state' => kz_json(KZ_RAM . '/state.json', new stdClass()), 'running' => kz_daemon('status') === 'running',
              'stopped_by_user' => file_exists(LBPLOGDIR . '/stopped_by_user'), 'now' => time(),
              'mail' => !empty($mail['EMAIL']) && isset($mail['ACTIVATE_MAIL']) && in_array(strtolower((string)$mail['ACTIVATE_MAIL']), array('1', 'true', 'on', 'yes', 'enabled'), true),
              'setup_running' => file_exists(LBPLOGDIR . '/setup.running') && time() - filemtime(LBPLOGDIR . '/setup.running') < 1800,
              'restore_ts' => file_exists(KZ_BEFORE) ? filemtime(KZ_BEFORE) : 0,
              'events' => kz_history(kz_json(LBPDATADIR . '/events.json', array()), kz_json(LBPDATADIR . '/journal.json', array()), kz_json(LBPDATADIR . '/wrong.json', array()))));

case 'save_camera':
    $c = isset($in['camera']) && is_array($in['camera']) ? $in['camera'] : fail('Keine Daten');
    $orig = str_in($c, 'orig_id');
    $id = strtolower(str_in($c, 'id'));
    if (!preg_match('/^[a-z0-9_]{1,20}$/', $id) || $id === 'status' || $id === 'service') fail('Kennung: 1–20 Zeichen a–z, 0–9, _ (wird Teil der MQTT-Themen)');
    $url = str_in($c, 'url', 500);
    if (!preg_match('#^(https?|rtsp)://[^\s"\'<>]+$#i', $url)) fail('Adresse muss mit http://, https:// oder rtsp:// beginnen');
    if (preg_match('#^[a-z]+://[^/]*@#i', $url)) fail('Bitte Benutzer und Passwort in die eigenen Felder eintragen, nicht in die Adresse');
    $old = null;
    foreach ($cfg['cameras'] as $o) if ($o['id'] === $orig) $old = $o;
    $pw = isset($c['password']) ? (string)$c['password'] : '';
    if ($pw === '********') $pw = $old && isset($old['password']) ? $old['password'] : '';
    $n = array('id' => $id, 'name' => str_in($c, 'name', 60) ?: $id, 'url' => $url, 'user' => str_in($c, 'user', 100), 'password' => substr($pw, 0, 200),
               'roi' => $old && isset($old['roi']) ? $old['roi'] : null, 'zone' => $old && isset($old['zone']) ? $old['zone'] : null, 'areas' => $old && isset($old['areas']) ? $old['areas'] : array(), 'ground' => $old && isset($old['ground']) ? $old['ground'] : null, 'video' => $old && isset($old['video']) ? $old['video'] : '',
               'watch' => $old && isset($old['watch']) ? $old['watch'] : array(), 'onvif' => $old && !empty($old['onvif']),
               'motion' => $old && isset($old['motion']) ? $old['motion'] : null, 'focus' => $old && isset($old['focus']) ? $old['focus'] : null,
               'hide' => $old && isset($old['hide']) ? $old['hide'] : array(), 'hide_views' => $old && isset($old['hide_views']) ? $old['hide_views'] : array(),
               'hide_skip' => !empty($old['hide_skip']) ? $old['hide_skip'] : 0, 'hide_ask' => $old ? !empty($old['hide_ask']) : true, 'hide_show' => !empty($old['hide_show']) && !empty($old['hide']) ? $old['hide_show'] : 0);          // no pictures are kept until the user has answered
    $list = array();
    foreach ($cfg['cameras'] as $o) {
        if ($o['id'] === $orig) { $list[] = $n; continue; }
        if ($o['id'] === $id) fail("Kennung $id ist schon vergeben");
        $list[] = $o;
    }
    if (!$old) $list[] = $n;
    if (count($list) > 8) fail('Höchstens 8 Kameras');
    $cfg['cameras'] = $list;
    save($cfg);

case 'delete_camera':
    $id = str_in($in, 'id');
    $cfg['cameras'] = array_values(array_filter($cfg['cameras'], function ($o) use ($id) { return $o['id'] !== $id; }));
    if (preg_match('/^[a-z0-9_]{1,20}$/', $id)) { @unlink(KZ_RAM . "/preview_$id.jpg"); @unlink(KZ_RAM . "/last_$id.jpg"); }
    save($cfg);

case 'save_roi':
    $r = isset($in['roi']) && is_array($in['roi']) ? $in['roi'] : null;
    if ($r && !($r = kz_shape($r))) fail('Bereich: 3 bis 40 Ecken setzen und größer zeichnen');
    foreach ($cfg['cameras'] as &$c) if ($c['id'] === str_in($in, 'id')) $c[str_in($in, 'what') === 'zone' ? 'zone' : 'roi'] = $r;
    unset($c);
    save($cfg);

case 'save_area':                                          // additional area: new (id 0), changed or deleted (del)
    $a = isset($in['area']) && is_array($in['area']) ? $in['area'] : array();
    $no = isset($a['id']) ? (int)$a['id'] : 0;
    foreach ($cfg['cameras'] as &$c) if ($c['id'] === str_in($in, 'id')) {
        $list = kz_areas(isset($c['areas']) ? $c['areas'] : array());
        if (!empty($in['del'])) $list = array_filter($list, function ($o) use ($no) { return $o['id'] !== $no; });
        else {
            $ids = array_column($list, 'id');
            if (!$no && count($list) >= 6) fail('Höchstens 6 zusätzliche Bereiche');
            if (!$no) $a['id'] = $no = $ids ? max($ids) + 1 : 1;
            $new = kz_areas(array($a));
            if (!$new) fail('Bereich: Name eingeben, 3 bis 40 Ecken setzen und größer zeichnen');
            foreach ($list as $o) if ($o['id'] !== $no && mb_strtolower($o['name']) === mb_strtolower($new[0]['name'])) fail('Diesen Namen gibt es schon');
            $k = array_search($no, $ids, true);
            if ($k === false) $list[] = $new[0]; else $list[$k] = $new[0];
        }
        $c['areas'] = array_values($list);
    }
    unset($c);
    save($cfg);

case 'save_ground':                                        // the own property as polygon
    $p = array();
    foreach (isset($in['points']) && is_array($in['points']) ? $in['points'] : array() as $q)
        $p[] = array(round((float)num(isset($q[0]) ? $q[0] : null, 0, 1, 'Grundstück'), 4), round((float)num(isset($q[1]) ? $q[1] : null, 0, 1, 'Grundstück'), 4));
    if ($p && (count($p) < 3 || count($p) > 40)) fail('Grundstück: 3 bis 40 Punkte');
    foreach ($cfg['cameras'] as &$c) if ($c['id'] === str_in($in, 'id')) $c['ground'] = $p ?: null;
    unset($c);
    save($cfg);

case 'save_hide':                                          // public areas as polygons, blackened in every picture
    $id = str_in($in, 'id', 20);
    $areas = array();
    foreach (isset($in['areas']) && is_array($in['areas']) ? $in['areas'] : array() as $a) {
        $p = array();
        foreach (is_array($a) ? $a : array() as $q)
            $p[] = array(round((float)num(isset($q[0]) ? $q[0] : null, 0, 1, 'Öffentlicher Bereich'), 4), round((float)num(isset($q[1]) ? $q[1] : null, 0, 1, 'Öffentlicher Bereich'), 4));
        if (count($p) < 3 || count($p) > 44) fail('Öffentlicher Bereich: 3 bis 44 Punkte');
        $areas[] = $p;
    }
    if (count($areas) > 6) fail('Höchstens 6 Bereiche');
    $view = array();
    foreach (isset($in['view']) && is_array($in['view']) ? $in['view'] : array() as $v) $view[] = (int)num($v, 0, 255, 'Ansicht');
    if (count($view) !== 576) $view = null;
    foreach ($cfg['cameras'] as &$c) if ($c['id'] === $id) {
        $same = !empty($in['same']);                       // the border still fits, only the light is different: one more view
        if (!$same) { $c['hide'] = $areas; $c['hide_ask'] = false; $c['hide_skip'] = $areas || !empty($in['undo']) ? 0 : time(); if (!$areas) $c['hide_show'] = 0; }
        $old = $same && isset($c['hide_views']) && is_array($c['hide_views']) ? $c['hide_views'] : array();
        $c['hide_views'] = $view && !empty($c['hide']) ? array_slice(array_merge($old, array($view)), -6) : $old;
        if (!$same) kz_spots_clear($c['id']);
        if (!$same) foreach (array('last', 'preview', 'flash', 'raw', 'live') as $k) @unlink(KZ_RAM . "/{$k}_{$c['id']}.jpg");
    }
    unset($c);
    save($cfg);

case 'save_hide_show':                                     // the public area stays visible, the border still counts; only after a warning
    foreach ($cfg['cameras'] as &$c) if ($c['id'] === str_in($in, 'id', 20)) {
        if (!empty($in['on']) && empty($c['hide'])) fail('Zuerst die öffentliche Grenze festlegen');
        $c['hide_show'] = !empty($in['on']) ? time() : 0;
        kz_spots_clear($c['id']);
        foreach (array('last', 'preview', 'flash', 'raw', 'live') as $k) @unlink(KZ_RAM . "/{$k}_{$c['id']}.jpg");
    }
    unset($c);
    save($cfg);

case 'pictures_clear':                                     // pictures of the journal; the entries stay
    $n = 0;
    foreach (glob(LBPDATADIR . '/pictures/*.jpg') ?: array() as $p) if (preg_match('/^\d{1,12}_[0-9a-f]{8}\.jpg$/', basename($p)) && @unlink($p)) $n++;
    out(array('ok' => true, 'n' => $n));

case 'save_vehicle':
    $v = isset($in['vehicle']) && is_array($in['vehicle']) ? $in['vehicle'] : fail('Keine Daten');
    $id = (int)(isset($v['id']) ? $v['id'] : 0);
    $plate = strtoupper(str_in($v, 'plate', 15));
    $norm = preg_replace('/[^A-Z0-9]/', '', strtr($plate, array('Ä' => 'A', 'Ö' => 'O', 'Ü' => 'U', 'ä' => 'A', 'ö' => 'O', 'ü' => 'U')));
    if (strlen($norm) < 4 || strlen($norm) > 10) fail('Kennzeichen: 4 bis 10 Buchstaben und Ziffern');
    $name = str_in($v, 'name', 40);
    if ($name === '') fail('Name fehlt');
    $max = 0; $found = false;
    foreach ($cfg['vehicles'] as $o) $max = max($max, (int)$o['id']);
    $n = array('id' => $id ?: $max + 1, 'name' => $name, 'plate' => $plate, 'enabled' => !empty($v['enabled']), 'street' => !empty($v['street']));
    foreach ($cfg['vehicles'] as &$o) if ((int)$o['id'] === $n['id']) {
        if (!isset($v['street'])) $n['street'] = !empty($o['street']);
        if (isset($o['access'])) $n['access'] = $o['access'];
        if (!empty($o['skip'])) $n['skip'] = $o['skip'];
        $n['words'] = isset($v['words']) ? kz_words(str_in($v, 'words', 700)) : (isset($o['words']) ? $o['words'] : array());
        $o = $n; $found = true;
    }
    unset($o);
    if (!$found) $cfg['vehicles'][] = $n + array('words' => kz_words(str_in($v, 'words', 700)));
    if (count($cfg['vehicles']) > 30) fail('Höchstens 30 Fahrzeuge');
    save($cfg);

case 'add_words':                                          // lettering from the journal for an own vehicle, in addition to what it has
    $id = (int)(isset($in['id']) ? $in['id'] : 0);
    $new = kz_words(isset($in['words']) && is_array($in['words']) ? $in['words'] : array());
    if (!$new) fail('Mindestens einen Text mit 3 bis 60 Zeichen wählen');
    $found = false;
    foreach ($cfg['vehicles'] as &$o) if ((int)$o['id'] === $id) {
        $all = array_merge(isset($o['words']) && is_array($o['words']) ? $o['words'] : array(), $new);
        if (count(array_unique(array_map('mb_strtolower', $all))) > 10) fail('Höchstens 10 Texte je Fahrzeug. Lösche zuerst welche bei „Fahrzeuge“');
        $o['words'] = kz_words($all);
        $found = true;
    }
    unset($o);
    if (!$found) fail('Fahrzeug nicht gefunden');
    save($cfg);

case 'suggestions':                                        // letterings the service has read on own cars, on at least two drives
    $rows = array();
    $all = kz_json(LBPDATADIR . '/suggest.json', array());
    foreach ($cfg['vehicles'] as $o) {
        $have = array_map('mb_strtolower', array_merge(isset($o['words']) && is_array($o['words']) ? $o['words'] : array(), isset($o['skip']) && is_array($o['skip']) ? $o['skip'] : array()));
        foreach (isset($all[$o['id']]) && is_array($all[$o['id']]) ? $all[$o['id']] : array() as $r)
            if (isset($r['text'], $r['n']) && $r['n'] >= 2 && kz_words(array($r['text'])) && !array_intersect(array_map('mb_strtolower', kz_words(array($r['text']))), $have))
                $rows[] = array('id' => (int)$o['id'], 'text' => current(kz_words(array($r['text']))), 'n' => (int)$r['n']);
    }
    out(array('ok' => true, 'rows' => $rows));

case 'skip_words':                                         // the user does not want this suggestion
    $id = (int)(isset($in['id']) ? $in['id'] : 0);
    $new = kz_words(isset($in['words']) && is_array($in['words']) ? $in['words'] : array());
    if (!$new) fail('Kein Text');
    $found = false;
    foreach ($cfg['vehicles'] as &$o) if ((int)$o['id'] === $id) {
        $o['skip'] = array_slice(array_values(array_unique(array_merge($new, isset($o['skip']) && is_array($o['skip']) ? $o['skip'] : array()))), 0, 30);
        $found = true;
    }
    unset($o);
    if (!$found) fail('Fahrzeug nicht gefunden');
    save($cfg);

case 'save_access':                                        // headlight flash and proofs of one vehicle
    $id = (int)(isset($in['id']) ? $in['id'] : 0);
    $list = array();
    foreach (isset($in['proofs']) && is_array($in['proofs']) ? $in['proofs'] : array() as $p) {
        if (!is_array($p)) fail('Keine Daten');
        $topic = str_in($p, 'topic', 200);
        $name = str_in($p, 'name', 60);
        if ($name === '' || $topic === '' || preg_match('/[+#\x00-\x1f]/', $topic)) fail('Nachweis: Name und MQTT-Thema ohne + und # angeben');
        $value = str_in($p, 'value', 60);
        $list[] = array('name' => $name, 'topic' => $topic, 'field' => str_in($p, 'field', 60), 'value' => $value === '' ? '1' : $value, 'kind' => str_in($p, 'kind') === 'event' ? 'event' : 'state');
        if (isset($p['car']) && is_bool($p['car']) && $list[count($list) - 1]['kind'] === 'state') $list[count($list) - 1]['car'] = $p['car'];   // drives with the car
    }
    if (count($list) > 6) fail('Höchstens 6 Nachweise je Fahrzeug');
    $mode = str_in($in, 'mode');
    if (!in_array($mode, array('all', 'any', 'one', 'plate'), true)) $mode = 'all';
    if ($mode !== 'plate' && !$list && (!empty($in['output']) || !empty($in['close']))) fail('Für diese Freigabe mindestens einen Nachweis wählen');
    $found = false;
    foreach ($cfg['vehicles'] as &$o) if ((int)$o['id'] === $id) { $o['access'] = array('flash' => !empty($in['flash']), 'output' => !empty($in['output']), 'close' => !empty($in['close']), 'spot' => !empty($in['spot']), 'mode' => $mode, 'proofs' => $list); $found = true; }
    unset($o);
    if (!$found) fail('Fahrzeug nicht gefunden');
    save($cfg);

case 'save_video':
    $url = str_in($in, 'video', 500);
    if ($url !== '' && !preg_match('#^rtsp://[^\s"\'<>@]+$#i', $url)) fail('Videostrom: Adresse muss mit rtsp:// beginnen, ohne Benutzer und Passwort darin');
    foreach ($cfg['cameras'] as &$o) if ($o['id'] === str_in($in, 'id', 20)) $o['video'] = $url;
    unset($o);
    save($cfg);

case 'triggers':
    out(kz_cli('triggers', array(), 20));

case 'save_watch':                                         // additional triggers of a camera: gate contact, button
    $list = array();
    foreach (isset($in['list']) && is_array($in['list']) ? $in['list'] : array() as $p) {
        if (!is_array($p)) fail('Keine Daten');
        $topic = str_in($p, 'topic', 200);
        $name = str_in($p, 'name', 60);
        if ($name === '' || $topic === '' || preg_match('/[+#\x00-\x1f]/', $topic)) fail('Auslöser: Name und MQTT-Thema ohne + und # angeben');
        if (strpos($topic, $cfg['mqtt']['prefix'] . '/') === 0) fail('Auslöser: Eigene Werte des Plugins sind nicht möglich');
        $value = str_in($p, 'value', 60);
        $list[] = array('name' => $name, 'topic' => $topic, 'field' => str_in($p, 'field', 60), 'value' => $value === '' ? '1' : $value, 'kind' => in_array(str_in($p, 'kind'), array('event', 'alarm'), true) ? str_in($p, 'kind') : 'state');
    }
    if (count($list) > 6) fail('Höchstens 6 Auslöser je Kamera');
    if ($list && empty($cfg['mqtt']['enabled'])) fail('Dafür muss MQTT eingeschaltet sein (Reiter Loxone)');
    $found = false;
    foreach ($cfg['cameras'] as &$o) if ($o['id'] === str_in($in, 'id', 20)) { $o['watch'] = $list; $found = true; }
    unset($o);
    if (!$found) fail('Kamera nicht gefunden');
    save($cfg);

case 'save_tts':                                           // spoken messages
    $s = isset($in['tts']) && is_array($in['tts']) ? $in['tts'] : fail('Keine Daten');
    $rows = function ($k) use ($s) { return isset($s[$k]) && is_array($s[$k]) ? array_filter($s[$k], 'is_array') : array(); };
    $ints = function ($a, $max) { return array_values(array_unique(array_filter(array_map('intval', array_filter(is_array($a) ? $a : array(), 'is_numeric')), function ($n) use ($max) { return $n >= 0 && $n <= $max; }))); };
    $zones = $ids = array();
    foreach ($rows('zones') as $z) {
        $id = isset($z['id']) ? (int)$z['id'] : 0;
        $input = str_in($z, 'input', 80);
        $name = str_in($z, 'name', 40);
        if ($input === '' && $name === '') continue;
        if ($input === '') fail(($name ?: 'Audiozone') . ': Name des virtuellen Texteingangs fehlt');
        if (preg_match('#[/\\\\\x00-\x1f]#', $input)) fail('Texteingang „' . $input . '“: ohne / und \\');
        if ($id < 1 || $id > 999 || isset($ids[$id])) fail('Audiozone ungültig');
        $ids[$id] = true;
        $zones[] = array('id' => $id, 'name' => $name !== '' ? $name : $input, 'input' => $input);
    }
    if (count($zones) > 10) fail('Höchstens 10 Audiozonen');
    $events = array();
    foreach ($rows('events') as $e) {
        $ev = str_in($e, 'event', 20);
        if (!in_array($ev, array('arrived', 'left', 'stopped', 'delivered', 'passed', 'here', 'gone', 'unknown', 'waste', 'waste_done', 'blocked'), true)) fail('Unbekannte Meldung');
        $events[] = array('event' => $ev, 'zones' => array_values(array_filter($ints(isset($e['zones']) ? $e['zones'] : array(), 999), function ($n) use ($ids) { return isset($ids[$n]); })), 'text' => str_in($e, 'text', 160));
    }
    $q = isset($s['quiet']) && is_array($s['quiet']) ? $s['quiet'] : array();
    $times = array();
    foreach (isset($q['times']) && is_array($q['times']) ? $q['times'] : array() as $t) if (is_array($t)) {
        $from = str_in($t, 'from', 5);
        $to = str_in($t, 'to', 5);
        $days = $ints(isset($t['days']) ? $t['days'] : array(), 6);
        foreach (array($from, $to) as $x) if (!preg_match('/^([01]\d|2[0-3]):[0-5]\d$/', $x)) fail('Sperrzeit: Uhrzeit von und bis angeben');
        if (!$days) fail('Sperrzeit ' . $from . '–' . $to . ': mindestens einen Tag wählen');
        $times[] = array('days' => $days, 'from' => $from, 'to' => $to);
    }
    if (count($times) > 10) fail('Höchstens 10 Sperrzeiten');
    if (!empty($s['enabled']) && empty($cfg['consent']['tts'])) fail('Zuerst den Datenschutzhinweis zur Sprachausgabe bestätigen');
    if (!empty($s['enabled']) && !$zones) fail('Zuerst mindestens eine Audiozone eintragen');
    $cfg['tts'] = array('enabled' => !empty($s['enabled']), 'ms' => str_in($s, 'ms', 10) ?: '1', 'zones' => $zones, 'events' => $events, 'skip' => $ints(isset($s['skip']) ? $s['skip'] : array(), 99999),
                        'quiet' => array('enabled' => !empty($q['enabled']), 'times' => $times));
    save($cfg);

case 'save_onvif':                                         // alarms of the camera itself
    $found = false;
    foreach ($cfg['cameras'] as &$o) if ($o['id'] === str_in($in, 'id', 20)) { $o['onvif'] = !empty($in['on']); $found = true; }
    unset($o);
    if (!$found) fail('Kamera nicht gefunden');
    save($cfg);

case 'save_motion':                                        // the plugin itself looks for movement
    $found = false;
    foreach ($cfg['cameras'] as &$o) if ($o['id'] === str_in($in, 'id', 20)) { $o['motion'] = array('on' => !empty($in['on']), 'level' => (int)num(isset($in['level']) ? $in['level'] : 2, 1, 3, 'Empfindlichkeit')); $found = true; }
    unset($o);
    if (!$found) fail('Kamera nicht gefunden');
    save($cfg);

case 'save_focus':                                         // sharpness: watching, focusing, own access for controlling
    $f = isset($in['focus']) && is_array($in['focus']) ? $in['focus'] : fail('Keine Daten');
    $found = false;
    foreach ($cfg['cameras'] as &$o) if ($o['id'] === str_in($in, 'id', 20)) {
        $how = str_in($f, 'how', 10);
        if (!in_array($how, array('', 'instar', 'onvif', 'url'), true)) fail('Weg zum Scharfstellen unbekannt');
        $url = str_in($f, 'url', 500);
        if ($how === 'url') {
            if (!preg_match('#^https?://[^\s"\'<>@]+$#i', $url)) fail('Eigene Adresse muss mit http:// oder https:// beginnen und darf keine Anmeldung enthalten');
            if (strcasecmp((string)parse_url($url, PHP_URL_HOST), (string)parse_url($o['url'], PHP_URL_HOST)) !== 0) fail('Die eigene Adresse muss zur selben Kamera führen');
        }
        $user = str_in($f, 'user', 100);
        $pw = isset($f['password']) && is_string($f['password']) ? $f['password'] : '';
        if ($pw === '********') $pw = isset($o['focus']['password']) ? $o['focus']['password'] : '';
        $o['focus'] = array('watch' => !empty($f['watch']), 'auto' => !empty($f['watch']) && !empty($f['auto']), 'how' => $how, 'url' => $url, 'user' => $user, 'password' => $user === '' ? '' : substr($pw, 0, 200));
        $found = true;
    }
    unset($o);
    if (!$found) fail('Kamera nicht gefunden');
    save($cfg);

case 'focus_test':
    out(kz_cli('focus-test', array('camera' => str_in($in, 'id', 20)), 40));

case 'focus':
    out(kz_cli(empty($in['ok']) ? 'focus' : 'focus-ok', array('camera' => str_in($in, 'id', 20)), 10));

case 'tune':                                               // picture settings of the camera: test, apply, back, own values
    if (str_in($in, 'do') === 'own') {
        $mode = str_in($in, 'mode');
        $keys = $mode === 'dark' ? array('wdr' => array(0, 1), 'ir' => array(0, 100), 'iso' => array(1, 32)) : array('dwdr' => array(0, 1), 'diso' => array(1, 32));
        if (!in_array($mode, array('dark', 'light', 'day'), true)) fail('Unbekannt');
        $v = array();
        foreach ($keys as $k => $r) if (isset($in['values'][$k])) $v[] = $k . '=' . (int)num($in['values'][$k], $r[0], $r[1], array('ir' => 'Infrarot-Stärke', 'iso' => 'ISO-Obergrenze', 'diso' => 'ISO-Obergrenze')[$k] ?? 'WDR');
        out(kz_cli('tune-own', array('camera' => str_in($in, 'id', 20), 'values' => $mode . ' ' . implode(',', $v)), 10));
    }
    $do = array('test' => 'tune', 'dark' => 'tune-dark', 'light' => 'tune-light', 'day' => 'tune-day', 'set' => 'tune-set', 'undo' => 'tune-undo', 'dayset' => 'tune-day-set', 'dayundo' => 'tune-day-undo', 'read' => 'tune-read');
    out(kz_cli(isset($in['do'], $do[(string)$in['do']]) ? $do[(string)$in['do']] : fail('Unbekannt'), array('camera' => str_in($in, 'id', 20)), 10));

case 'onvif_test':
    out(kz_cli('onvif-test', array('camera' => str_in($in, 'id', 20)), 40));

case 'speech_test':
    if (empty($cfg['consent']['tts'])) fail('Zuerst den Datenschutzhinweis zur Sprachausgabe bestätigen');
    out(kz_cli('speech-test', array('camera' => (int)(isset($in['zone']) ? $in['zone'] : 0)), 20));

case 'proofs':
    out(kz_cli('proofs', array(), 20));

case 'flash_test':
    out(kz_cli(empty($in['mail']) ? 'flash-test' : 'flash-mail', array('camera' => str_in($in, 'id', 20)), 10));

case 'flash_site':                                         // page on the phone
    $v = null;
    foreach ($cfg['vehicles'] as $o) if ((int)$o['id'] === (int)str_in($in, 'vehicle', 8)) $v = $o;
    if (!$v) fail('Fahrzeug nicht gefunden');
    if (empty($v['access']['flash'])) fail('Zuerst beim Fahrzeug die Lichthupe einschalten (Reiter Fahrzeuge)');
    out(kz_cli('flash-site', array('camera' => str_in($in, 'id', 20), 'values' => (int)$v['id'] . (str_in($in, 'kind') === 'close' ? ' close' : ' open')), 10));

case 'flash_stop':
    out(kz_cli('flash-stop', array('camera' => str_in($in, 'id', 20)), 10));

case 'flash_forget':
    out(kz_cli('flash-forget', array('camera' => str_in($in, 'id', 20), 'values' => (int)str_in($in, 'vehicle', 8) . (str_in($in, 'kind') === 'close' ? ' close' : ' open')), 10));

case 'flash_clear':                                        // pictures and rows of lights that did not count
    out(kz_cli('flash-clear', array('camera' => str_in($in, 'id', 20)), 10));

case 'flash_own':                                          // values for one kind of light; without values the usual ones again
    $mode = str_in($in, 'mode');
    if (!in_array($mode, array('dark', 'light', 'day'), true)) fail('Unbekannt');
    if (isset($in['need'], $in['gap'])) $mode .= ' need=' . (int)num($in['need'], 30, 150, 'Helligkeit') . ',gap=' . (int)num($in['gap'], 20, 90, 'Restlicht');
    out(kz_cli('flash-own', array('camera' => str_in($in, 'id', 20), 'values' => $mode), 10));

case 'delete_vehicle':
    $id = (int)$in['id'];
    kz_spots_clear('*', $id);
    $cfg['vehicles'] = array_values(array_filter($cfg['vehicles'], function ($o) use ($id) { return (int)$o['id'] !== $id; }));
    save($cfg);

case 'save_settings':
    $s = isset($in['settings']) && is_array($in['settings']) ? $in['settings'] : fail('Keine Daten');
    if (isset($s['mqtt_prefix'])) {
        $p = str_in($s, 'mqtt_prefix', 60);
        if (!preg_match('#^[A-Za-z0-9_\-]+(/[A-Za-z0-9_\-]+)*$#', $p)) fail('MQTT-Präfix: Buchstaben, Ziffern, _ - und / (nicht am Rand)');
        $cfg['mqtt'] = array('enabled' => !empty($s['mqtt_enabled']), 'prefix' => $p);
        $cfg['udp'] = array('enabled' => !empty($s['udp_enabled']), 'ms' => str_in($s, 'udp_ms', 60), 'port' => (int)num($s['udp_port'], 1, 65535, 'UDP-Port'));
        if (!empty($s['new_key'])) $cfg['trigger_key'] = bin2hex(random_bytes(12));
    } else {
        $cfg['enabled'] = !empty($s['enabled']);
        $cfg['recognition'] = array('seconds' => (int)num($s['seconds'], 2, 60, 'Dauer'), 'interval' => (float)num($s['interval'], 0.3, 10, 'Abstand'),
            'threads' => (int)num($s['threads'], 1, 4, 'Prozessorkerne'), 'min_hits' => (int)num($s['min_hits'], 1, 10, 'Übereinstimmungen'),
            'min_conf' => round(num($s['min_conf'], 50, 100, 'Sicherheit') / 100, 2), 'tolerant' => !empty($s['tolerant']), 'whole' => !empty($s['whole']), 'film' => !empty($s['film']));
        $cfg['hold_seconds'] = (int)num($s['hold_seconds'], 1, 600, 'Anzeigedauer');
        $cfg['repeat_minutes'] = (int)num($s['repeat_minutes'], 0, 1440, 'Wiederholsperre');
        $cfg['keep_unknown'] = !empty($s['keep_unknown']);
        if (!$cfg['keep_unknown']) $cfg['consent']['unknown'] = 0;
        elseif (!empty($s['unknown_ok']) && empty($cfg['consent']['unknown'])) $cfg['consent']['unknown'] = time();
        $cfg['notify'] = array('enabled' => !empty($s['notify_enabled']), 'camera' => !empty($s['notify_camera']), 'worker' => !empty($s['notify_worker']), 'waste' => !empty($cfg['notify']['waste']));
        $cfg['pictures'] = array('days' => (int)num($s['picture_days'], 0, 30, 'Bilder im Protokoll'));
        $cfg['journal'] = array('days' => (int)num($s['journal_days'], 0, 3650, 'Protokoll'));
    }
    save($cfg);

case 'adapters':                                           // which plugins are there and what they offer
    out(kz_cli('adapters', array(), 20));

case 'save_adapters':
    $s = isset($in['adapters']) && is_array($in['adapters']) ? $in['adapters'] : fail('Keine Daten');
    $w = isset($s['waste']) && is_array($s['waste']) ? $s['waste'] : fail('Keine Daten');
    $place = str_in($w, 'place', 40);
    if (!preg_match('/^[a-z0-9_]*$/', $place)) fail('Ort ungültig');
    $cfg['waste'] = array('enabled' => !empty($w['enabled']), 'place' => $place, 'hour' => (int)num(isset($w['hour']) ? $w['hour'] : 18, 0, 23, 'Uhrzeit der Erinnerung'));
    $cfg['notify']['waste'] = !empty($w['notify']);
    $cfg['woist'] = kz_woist(isset($s['woist']) ? $s['woist'] : array());
    if ($cfg['woist']['enabled'] && !$cfg['woist']['drivers']) fail('Wo ist?: Ordne mindestens einem Fahrzeug eine Person zu');
    $cfg['shelly'] = kz_shelly(isset($s['shelly']) ? $s['shelly'] : array());
    save($cfg);

case 'save_courier':
    $s = isset($in['courier']) && is_array($in['courier']) ? $in['courier'] : fail('Keine Daten');
    $own = $used = $more = array();
    $had = array();
    foreach (array_merge($cfg['courier']['own'], $cfg['courier']['more']) as $o) $had[] = isset($o['plate']) ? $o['plate'] : '';
    $read = function ($o, $name) use ($cfg, $had) {                                      // texts and plate of one row
        $words = array_values(array_filter(array_map('trim', explode(',', str_in($o, 'text', 400))), 'strlen'));
        $plate = strtoupper(str_in($o, 'plate', 15));
        $norm = strlen(preg_replace('/[^A-Z0-9]/', '', strtr($plate, array('Ä' => 'A', 'Ö' => 'O', 'Ü' => 'U', 'ä' => 'A', 'ö' => 'O', 'ü' => 'U'))));
        if ($plate !== '' && ($norm < 4 || $norm > 10)) fail($name . ' – Kennzeichen: 4 bis 10 Buchstaben und Ziffern');
        if ($plate !== '' && empty($cfg['consent']['plates']) && !in_array($plate, $had, true)) fail($name . ' – Kennzeichen: zuerst den Datenschutzhinweis bestätigen');
        if (count($words) > 10) fail($name . ': höchstens 10 Texte');
        foreach ($words as $w) if (mb_strlen($w) < 3 || mb_strlen($w) > 60 || !preg_match('/[\p{L}\p{N}]{2}/u', $w)) fail('Text „' . $w . '“: 3 bis 60 Zeichen');
        return array($words, $plate);
    };
    foreach (isset($s['more']) && is_array($s['more']) ? $s['more'] : array() as $o) if (is_array($o)) {      // additions to built-in services
        $no = isset($o['no']) ? (int)$o['no'] : 0;
        if ($no < 1 || $no > 8) continue;
        list($words, $plate) = $read($o, 'Paketdienst Nr. ' . $no);
        if ($words || $plate !== '') $more[] = array('no' => $no, 'words' => $words, 'plate' => $plate);
    }
    foreach (isset($s['own']) && is_array($s['own']) ? $s['own'] : array() as $o) if (is_array($o)) {
        $name = str_in($o, 'name', 40);
        list($words, $plate) = $read($o, $name);
        if ($name === '' && !$words && $plate === '') continue;
        $cat = str_in($o, 'category', 30);
        if ($cat === '') fail(($name ?: 'Eintrag') . ': Kategorie fehlt, zum Beispiel Müllabfuhr');
        if ($name === '') fail('Eintrag ohne Namen');
        if (!$words && $plate === '') $words = array($name);
        if ($cat !== '' && mb_strlen($words ? $words[0] : 'xxx') < 3) fail($name . ': Text auf dem Fahrzeug fehlt');
        $no = isset($o['no']) ? (int)$o['no'] : 0;                       // the number stays the same for Loxone
        if ($no < 21 || $no > 99 || isset($used[$no])) $no = 0;
        if ($no) $used[$no] = true;
        $own[] = array('no' => $no, 'name' => $name, 'words' => $words, 'plate' => $plate, 'category' => $cat);
    }
    if (count($own) > 30) fail('Höchstens 30 eigene Einträge');
    foreach ($own as &$o) if (!$o['no']) { for ($n = 21; isset($used[$n]); $n++); $o['no'] = $n; $used[$n] = true; }
    unset($o);
    $off = array_values(array_filter(array_map('intval', isset($s['off']) && is_array($s['off']) ? $s['off'] : array()), function ($n) { return $n >= 1 && $n <= 8; }));
    $cfg['courier'] = array('enabled' => !empty($s['enabled']), 'lettering' => !empty($s['lettering']), 'off' => $off, 'own' => $own, 'more' => $more);
    save($cfg);

case 'unknown':
    out(array('ok' => true, 'rows' => kz_json(LBPDATADIR . '/unknown.json', array())));

case 'unknown_clear':
    $p = LBPDATADIR . '/unknown.json';
    if (file_exists($p) && file_put_contents($p, '[]', LOCK_EX) === false) fail('Liste nicht löschbar');
    out(array('ok' => true));

case 'save_consent':                                       // a privacy warning was read and confirmed
    $what = str_in($in, 'what', 20);
    if (!in_array($what, array('info', 'plates', 'unknown', 'tts', 'phones'), true)) fail('Unbekannter Hinweis');
    $off = !empty($in['off']);                             // taken back
    if ($what === 'info') {
        $user = isset($_SERVER['PHP_AUTH_USER']) ? $_SERVER['PHP_AUTH_USER'] : (isset($_SERVER['REMOTE_USER']) ? $_SERVER['REMOTE_USER'] : '');
        $pd = json_decode((string)@file_get_contents(LBHOMEDIR . '/data/system/plugindatabase.json'), true);
        $version = '';
        foreach (isset($pd['plugins']) && is_array($pd['plugins']) ? $pd['plugins'] : array() as $p) if (isset($p['folder'], $p['version']) && $p['folder'] === basename(LBPBINDIR)) $version = (string)$p['version'];
        if (!$off) {                                         // the statement has to reach the user by e-mail, otherwise nothing is confirmed
            $file = tempnam(sys_get_temp_dir(), 'kzinfo');
            file_put_contents($file, kz_info($cfg) . '<h4>Bestätigt</h4><p>' . date('d.m.Y H:i') . ($user !== '' ? ', LoxBerry-Benutzer ' . h($user) : '') . ($version !== '' ? ', Plugin-Version ' . h($version) : '') . '</p>');
            $r = kz_cli('info-mail', array('file' => $file), 70);
            @unlink($file);
            if (empty($r['ok'])) fail('Nicht bestätigt, die E-Mail ging nicht hinaus: ' . (isset($r['error']) ? $r['error'] : 'unbekannter Fehler'));
        }
        $cfg['consent']['ask'] = $off;
        $cfg['consent']['info'] = $off ? array('ts' => 0) : array('ts' => time(), 'info_text' => KZ_INFO, 'user' => mb_substr((string)$user, 0, 60), 'version' => $version, 'mail' => true);
    } else $cfg['consent'][$what] = $off ? 0 : time();
    if ($what === 'unknown' && $off) $cfg['keep_unknown'] = false;
    if ($what === 'tts' && $off) $cfg['tts']['enabled'] = false;
    if ($what === 'phones' && $off) $cfg['phones']['enabled'] = false;
    save($cfg);

case 'phones_on':                                          // page for the phones without login, for all of them
    if (!empty($in['on']) && empty($cfg['consent']['phones'])) fail('Zuerst den Hinweis bestätigen');
    $cfg['phones']['enabled'] = !empty($in['on']);
    save($cfg);

case 'save_phone':                                         // new (id 0) or changed
    $id = (int)str_in($in, 'id', 6);
    $name = kz_phone_name(str_in($in, 'name', 60));
    if ($name === '') fail('Name des Handys fehlt');
    if (empty($cfg['consent']['phones'])) fail('Zuerst den Hinweis bestätigen');
    $n = null;
    foreach ($cfg['phones']['list'] as $k => $p) {
        if ($p['id'] === $id) $n = $k;
        elseif (mb_strtolower($p['name']) === mb_strtolower($name)) fail('Diesen Namen gibt es schon');
    }
    if ($id && $n === null) fail('Handy nicht gefunden');
    if (!$id) {
        if (count($cfg['phones']['list']) >= 10) fail('Höchstens 10 Handys');
        $id = $cfg['phones']['list'] ? max(array_column($cfg['phones']['list'], 'id')) + 1 : 1;
        $n = count($cfg['phones']['list']);
        $cfg['phones']['list'][] = array('id' => $id, 'name' => $name, 'key' => bin2hex(random_bytes(16)));
        if ($n === 0) $cfg['phones']['enabled'] = true;
    }
    $cfg['phones']['list'][$n] = array('id' => $id, 'name' => $name, 'key' => $cfg['phones']['list'][$n]['key'], 'pics' => !empty($in['pics']), 'test' => !empty($in['test']));
    save($cfg);

case 'phone_link':                                         // the link with its QR code; renew: the old one is void at once
    $id = (int)str_in($in, 'id', 6);
    foreach ($cfg['phones']['list'] as &$p) if ($p['id'] === $id) {
        if (!empty($in['renew'])) {
            $p['key'] = bin2hex(random_bytes(16));
            if (!kz_save_config($cfg)) fail('Einstellungen nicht speicherbar');
            @unlink(kz_phone_file($id));
        }
        $url = kz_phone_link($p);
        out(array('ok' => true, 'url' => $url, 'svg' => base64_encode(kz_qr($url)), 'config' => masked($cfg)));
    }
    fail('Handy nicht gefunden');

case 'delete_phone':
    $id = (int)str_in($in, 'id', 6);
    $cfg['phones']['list'] = array_values(array_filter($cfg['phones']['list'], function ($p) use ($id) { return $p['id'] !== $id; }));
    @unlink(kz_phone_file($id));
    save($cfg);

case 'save_unknown':                                       // the page has asked before switching on
    $cfg['keep_unknown'] = !empty($in['on']);
    $cfg['consent']['unknown'] = $cfg['keep_unknown'] ? time() : 0;
    save($cfg);

case 'journal':
    $rows = kz_json(LBPDATADIR . '/journal.json', array());
    $wrong = kz_json(LBPDATADIR . '/wrong.json', array());
    out(array('ok' => true, 'now' => time(), 'journal' => array_slice($rows, 0, 1000), 'wrong' => (object)$wrong, 'stats' => kz_weeks($rows, $wrong, time())));

case 'journal_wrong':                                      // the service reads this file and corrects the state
    $k = str_in($in, 'k', 8);
    $keys = array();
    foreach (kz_json(LBPDATADIR . '/journal.json', array()) as $e) if (isset($e['k'])) $keys[$e['k']] = true;
    if (!isset($keys[$k])) fail('Eintrag nicht gefunden');
    $w = array_intersect_key(kz_json(LBPDATADIR . '/wrong.json', array()), $keys);
    if (empty($in['on'])) unset($w[$k]); else $w[$k] = array('ts' => time(), 'note' => str_in($in, 'note', 80));
    $p = LBPDATADIR . '/wrong.json';
    $um = umask(0077);
    $ok = file_put_contents("$p.tmp", json_encode((object)$w, JSON_UNESCAPED_UNICODE), LOCK_EX) !== false && rename("$p.tmp", $p);
    umask($um);
    if (!$ok) fail('Rückmeldung nicht speicherbar');
    out(array('ok' => true, 'wrong' => (object)$w));

case 'journal_clear':
    $p = LBPDATADIR . '/journal.json';
    if (file_exists($p) && file_put_contents($p, '[]', LOCK_EX) === false) fail('Protokoll nicht löschbar');
    foreach (glob(LBPDATADIR . '/pictures/*.jpg') ?: array() as $f) @unlink($f);
    @unlink(LBPDATADIR . '/wrong.json');
    out(array('ok' => true));

case 'backup':
    $pd = json_decode((string)@file_get_contents(LBHOMEDIR . '/data/system/plugindatabase.json'), true);
    $version = '';
    foreach (isset($pd['plugins']) && is_array($pd['plugins']) ? $pd['plugins'] : array() as $p) if (isset($p['folder'], $p['version']) && $p['folder'] === basename(LBPBINDIR)) $version = (string)$p['version'];
    $j = !empty($in['journal']);
    out(array('ok' => true, 'backup' => kz_backup($cfg, $version, !empty($in['secrets']), $j ? kz_json(LBPDATADIR . '/journal.json', array()) : null, $j ? kz_json(LBPDATADIR . '/wrong.json', array()) : array())));

case 'restore':
    $b = isset($in['backup']) ? $in['backup'] : null;
    try {
        list($new, $missing) = kz_restore($b, $cfg);
        list($rows, $wrong) = kz_restore_journal($b, kz_json(LBPDATADIR . '/journal.json', array()), function ($n) { return is_file(LBPDATADIR . '/pictures/' . $n); }, 5000);
    } catch (KzBackupError $e) { fail($e->getMessage()); }
    $um = umask(0077);
    $put = function ($p, $d) { return file_put_contents("$p.tmp", json_encode($d, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES), LOCK_EX) !== false && rename("$p.tmp", $p); };
    if (!$put(KZ_BEFORE, $cfg)) fail('Bisherige Einstellungen nicht sicherbar, es wurde nichts verändert');
    if (!empty($b['journal'])) {
        if ($wrong && !$put(LBPDATADIR . '/wrong.json', (object)(kz_json(LBPDATADIR . '/wrong.json', array()) + $wrong)) || !$put(LBPDATADIR . '/journal.json', $rows)) fail('Protokoll nicht speicherbar, die Einstellungen wurden nicht verändert');
    }
    umask($um);
    if (!kz_save_config($new)) fail('Einstellungen nicht speicherbar');
    kz_spots_clear();
    foreach (glob(KZ_RAM . '/{{last,preview,raw,flash,live}_,film/}*.jpg', GLOB_BRACE) ?: array() as $f) @unlink($f);         // the hidden areas may be others now
    out(array('ok' => true, 'config' => masked($new), 'missing' => $missing));

case 'auto_backups':                                       // made on this LoxBerry before every update (preupgrade.sh)
    $rows = array();
    foreach (glob(LBPDATADIR . '.backup/kennzeichen-*.json') ?: array() as $f) {
        if (!preg_match('/^kennzeichen-(\d{8}-\d{6})(?:-([\d.]+))?\.json$/', basename($f), $m)) continue;
        $c = kz_json($f, array());
        if (!isset($c['cameras'], $c['vehicles']) || !is_array($c['cameras']) || !is_array($c['vehicles'])) continue;
        $t = DateTime::createFromFormat('Ymd-His', $m[1]);
        $names = $ids = array();
        foreach ($c['cameras'] as $k) $ids[] = isset($k['id']) ? $k['id'] : '';
        foreach ($c['cameras'] as $k) $names[] = !empty($k['name']) ? $k['name'] : (isset($k['id']) ? $k['id'] : '?');
        $rows[] = array('name' => basename($f), 'ts' => $t ? $t->getTimestamp() : filemtime($f), 'version' => isset($m[2]) ? $m[2] : '', 'cameras' => $names, 'ids' => $ids, 'vehicles' => count($c['vehicles']));
    }
    usort($rows, function ($a, $b) { return $b['ts'] - $a['ts']; });
    out(array('ok' => true, 'rows' => $rows));

case 'auto_restore':
    $name = str_in($in, 'name', 80);
    $new = preg_match('/^kennzeichen-\d{8}-\d{6}(-[\d.]+)?\.json$/', $name) ? kz_json(LBPDATADIR . '.backup/' . $name, array()) : array();
    if (!isset($new['cameras'], $new['vehicles']) || !is_array($new['cameras']) || !is_array($new['vehicles'])) fail('Backup nicht gefunden oder beschädigt, es wurde nichts verändert');
    $um = umask(0077);
    if (file_put_contents(KZ_BEFORE . '.tmp', json_encode($cfg, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES), LOCK_EX) === false || !rename(KZ_BEFORE . '.tmp', KZ_BEFORE)) fail('Bisherige Einstellungen nicht sicherbar, es wurde nichts verändert');
    umask($um);
    if ($cfg['phones']['list']) { $new['phones'] = $cfg['phones']; $new['consent']['phones'] = $cfg['consent']['phones']; }      // a locked phone must not come back
    if (!kz_save_config($new)) fail('Einstellungen nicht speicherbar');
    kz_spots_clear();
    foreach (glob(KZ_RAM . '/{{last,preview,raw,flash,live}_,film/}*.jpg', GLOB_BRACE) ?: array() as $f) @unlink($f);         // the hidden areas may be others now
    out(array('ok' => true, 'config' => masked(kz_config())));

case 'auto_clear':
    foreach (glob(LBPDATADIR . '.backup/kennzeichen-*.json') ?: array() as $f) if (!@unlink($f)) fail('Backup nicht löschbar');
    out(array('ok' => true));

case 'restore_undo':
    $old = kz_json(KZ_BEFORE, array());
    if (!isset($old['cameras'], $old['vehicles'])) fail('Frühere Einstellungen nicht gefunden');
    if (!kz_save_config($old)) fail('Einstellungen nicht speicherbar');
    @unlink(KZ_BEFORE);
    $old = kz_config();
    kz_spots_clear();
    foreach (glob(KZ_RAM . '/{{last,preview,raw,flash,live}_,film/}*.jpg', GLOB_BRACE) ?: array() as $f) @unlink($f);
    out(array('ok' => true, 'config' => masked($old)));

case 'journal_csv':
    header('Content-Type: text/csv; charset=utf-8');
    header('Content-Disposition: attachment; filename="Kommen_und_Gehen.csv"');
    header('Cache-Control: no-store');
    echo "\xEF\xBB\xBFDatum;Uhrzeit;Kamera;Fahrzeug;Ereignis;Dauer davor (min);Aufschrift;Kategorie;Kennzeichen gelesen;Bestätigt durch\r\n";
    foreach (kz_json(LBPDATADIR . '/journal.json', array()) as $e) {
        $cell = function ($t) {
            $t = str_replace('"', '""', (string)$t);
            return '"' . (preg_match('/^[=+\-@\t]/', $t) ? "'" : '') . $t . '"';       // no formulas in the spreadsheet
        };
        $what = array('arrived' => 'eingetroffen', 'left' => 'weggefahren', 'stopped' => 'Zusteller ist da', 'delivered' => 'Zustellung erfolgt', 'passed' => 'vorbeigefahren, nichts dabei', 'here' => 'ist da', 'gone' => 'war da', 'by' => 'vorbeigefahren', 'lettering' => 'Aufschrift gelesen', 'flash' => 'Lichthupe erkannt');
        echo date('d.m.Y;H:i:s', (int)$e['ts']) . ';' . $e['camera'] . ';' . $cell($e['vehicle']) . ';' . (isset($what[$e['event']]) ? $what[$e['event']] : '') . ';'
            . (isset($e['seconds']) ? (int)round($e['seconds'] / 60) : '') . ';' . $cell(isset($e['text']) ? $e['text'] : (isset($e['proofs']) ? implode(', ', array_map(function ($p) { return $p['name'] . ($p['ok'] ? ': ja' : ': nein'); }, $e['proofs'])) : '')) . ';' . $cell(isset($e['category']) ? $e['category'] : ($e['id'] ? 'eigenes Fahrzeug' : '')) . ';'
            . (!in_array($e['event'], array('arrived', 'left'), true) || !isset($e['how']) ? '' : (!empty($e['plate']) || $e['how'] === 'plate' ? 'ja' : 'nein')) . ';'
            . $cell(implode(', ', array_filter(array(isset($e['by']) && (!isset($e['how']) || $e['how'] !== 'person') ? 'Sender ' . $e['by'] : '', !empty($e['person']) || isset($e['how']) && $e['how'] === 'person' ? 'Wo ist?' : '')))) . "\r\n";
    }
    exit;

case 'picture':
    out(kz_cli('picture', array('camera' => str_in($in, 'id', 20), 'recognize' => empty($in['recognize']) ? '0' : '1', 'raw' => empty($in['raw']) ? '0' : '1'), 75));

case 'seen_image':
    $p = LBPDATADIR . '/seen/' . str_in($in, 'k', 30) . '.jpg';
    if (!preg_match('#/seen/\d{1,12}_[0-9a-f]{8}\.jpg$#D', $p) || !is_file($p)) { http_response_code(404); exit; }
    header('Content-Type: image/jpeg');
    header('Cache-Control: no-store');
    readfile($p);
    exit;

case 'spot_image':                                         // how the car has to stand
    $p = LBPDATADIR . '/spots/' . str_in($in, 'id', 20) . '_' . (int)str_in($in, 'vehicle', 8) . '_' . str_in($in, 'kind', 5) . '_' . str_in($in, 'light', 5) . '.jpg';
    if (!preg_match('#/spots/[a-z0-9_]{1,20}_\d{1,8}_(open|close)_(dark|light|day)\.jpg$#D', $p) || !is_file($p)) { http_response_code(404); exit; }
    header('Content-Type: image/jpeg');
    header('Cache-Control: no-store');
    readfile($p);
    exit;

case 'event_image':
    $n = str_in($in, 'name', 40);
    $p = LBPDATADIR . '/pictures/' . $n;
    if (!preg_match('/^\d{1,12}_[0-9a-f]{8}\.jpg$/', $n) || !is_file($p)) { http_response_code(404); exit; }
    header('Content-Type: image/jpeg');
    header('Cache-Control: private, max-age=86400');
    readfile($p);
    exit;

case 'image':
    $id = str_in($in, 'id', 20);
    $kind = in_array(str_in($in, 'kind'), array('last', 'raw', 'live', 'flash'), true) ? str_in($in, 'kind') : 'preview';
    $p = KZ_RAM . "/{$kind}_$id.jpg";
    if (!preg_match('/^[a-z0-9_]{1,20}$/', $id) || !is_file($p)) { http_response_code(404); exit; }
    header('Content-Type: image/jpeg');
    header('Cache-Control: no-store');
    readfile($p);
    if ($kind === 'raw') @unlink($p);                      // uncovered: shown once, never kept
    exit;

case 'discover':
    out(kz_cli('discover', array(), 30));

case 'try':
    $url = str_in($in, 'url', 500);
    if (!preg_match('#^(https?|rtsp)://[^\s"\'<>@]+$#i', $url)) fail('Adresse muss mit http://, https:// oder rtsp:// beginnen, ohne Benutzer und Passwort darin');
    $name = 'try_' . bin2hex(random_bytes(8));
    $p = KZ_RAM . '/' . $name;
    if (!is_dir(KZ_RAM)) fail('Der Dienst läuft nicht');
    $um = umask(0077);
    $ok = file_put_contents($p, json_encode(array('id' => '_test', 'url' => $url, 'user' => str_in($in, 'user', 100), 'password' => substr(isset($in['password']) ? (string)$in['password'] : '', 0, 200))));
    umask($um);
    if ($ok === false) fail('Testbild nicht möglich');
    $r = kz_cli('try', array('camera' => $name), 55);
    if (file_exists($p)) unlink($p);
    out($r);

case 'trigger':
    out(kz_cli('trigger', array('camera' => str_in($in, 'id', 20)), 10));

case 'notify_test':
    out(kz_cli('notify-test', array(), 20));

case 'udp_ports':
    out(kz_cli('udp-ports', array(), 20));

case 'template':
    $kind = in_array(str_in($in, 'kind'), array('udp', 'mqtt', 'out'), true) ? str_in($in, 'kind') : 'udp';
    $names = array('udp' => 'VIU_Kennzeichen.xml', 'mqtt' => 'VIU_Kennzeichen_MQTT.xml', 'out' => 'VO_Kennzeichen.xml');
    header('Content-Type: application/xml; charset=utf-8');
    header('Content-Disposition: attachment; filename="' . $names[$kind] . '"');
    header('Cache-Control: no-store');
    echo shell_exec(kz_cmd('template', array('kind' => $kind, 'base' => 'http://' . LBSystem::get_localip()), 20) . ' 2>/dev/null');
    exit;

case 'setup':
    $flag = LBPLOGDIR . '/setup.running';
    if (file_exists($flag) && time() - filemtime($flag) < 1800) fail('Die Einrichtung läuft schon');
    @touch($flag);
    $log = LBPLOGDIR . '/setup.log';
    shell_exec('(' . kz_cmd('setup', array(), 1700) . ' > ' . escapeshellarg($log) . ' 2>&1; rm -f ' . escapeshellarg($flag) . ') > /dev/null 2>&1 &');
    out(array('ok' => true));

case 'log':
    $name = str_in($in, 'name') === 'setup' ? '/setup.log' : '/kennzeichen.log';
    $lines = explode("\n", rtrim((string)@file_get_contents(LBPLOGDIR . $name)));
    out(array('ok' => true, 'log' => implode("\n", array_slice($lines, -300))));

case 'daemon':
    $what = str_in($in, 'what');
    if (!in_array($what, array('restart', 'stop'), true)) fail('Unbekannt');
    if ($what === 'stop') @touch(LBPLOGDIR . '/stopped_by_user'); else @unlink(LBPLOGDIR . '/stopped_by_user');
    out(array('ok' => true, 'message' => kz_daemon($what)));

default:
    fail('Unbekannte Aktion');
}
