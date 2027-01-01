<?php
// Backup of the settings and the journal: making the file and checking one that is brought back. Only functions, no output
define('KZ_HIDDEN', '********');
define('KZ_SECRET_ARG', '/([?&](?:pwd|pass|passwd|password|-pwd|-password)=)[^&#]*/i');

class KzBackupError extends Exception {}

function kz_backup($cfg, $version, $secrets, $journal, $wrong) {
    if (!$secrets) {
        unset($cfg['trigger_key'], $cfg['phones'], $cfg['consent']['phones']);
        foreach ($cfg['cameras'] as &$c) {
            foreach (array('url', 'video') as $k) if (isset($c[$k])) $c[$k] = preg_replace(KZ_SECRET_ARG, '$1' . KZ_HIDDEN, $c[$k]);
            if (!empty($c['password'])) $c['password'] = KZ_HIDDEN;
            if (!empty($c['focus']['password'])) $c['focus']['password'] = KZ_HIDDEN;
            if (!empty($c['focus']['url'])) $c['focus']['url'] = preg_replace(KZ_SECRET_ARG, '$1' . KZ_HIDDEN, $c['focus']['url']);
        }
        unset($c);
    }
    $b = array('type' => 'kennzeichen-sicherung', 'format' => 1, 'version' => $version, 'ts' => time(), 'secrets' => (bool)$secrets, 'config' => $cfg);
    if ($journal !== null) { $b['journal'] = $journal; $b['wrong'] = (object)$wrong; }
    return $b;
}

// only plain values of a sensible size
function kz_plain($v, $depth = 0) {
    if ($depth > 9) throw new KzBackupError('Datei ist beschädigt');
    if (is_array($v)) { foreach ($v as $k => $x) { if (strlen((string)$k) > 60) throw new KzBackupError('Datei ist beschädigt'); kz_plain($x, $depth + 1); } }
    elseif (is_string($v) && (mb_strlen($v) > 600 || preg_match('/[\x00-\x08\x0b\x0c\x0e-\x1f]/', $v))) throw new KzBackupError('Datei ist beschädigt');
}

// same kinds of values as in the settings that apply now; what is missing or strange stays as it is
function kz_like($now, $new) {
    if (is_array($now)) {
        if (!is_array($new)) return $now;
        if (!$now || array_keys($now) === range(0, count($now) - 1)) return array_values($new);
        foreach ($now as $k => $v) if (array_key_exists($k, $new)) $now[$k] = kz_like($v, $new[$k]);
        return $now;
    }
    if (is_bool($now)) return is_scalar($new) ? (bool)$new : $now;
    if (is_int($now) || is_float($now)) return is_numeric($new) ? $new + 0 : $now;
    return is_scalar($new) ? (string)$new : $now;
}

function kz_points($list, $min, $max) {
    $out = array();
    foreach (is_array($list) ? $list : array() as $q) {
        if (!is_array($q) || !isset($q[0], $q[1]) || !is_numeric($q[0]) || !is_numeric($q[1]) || min($q[0], $q[1]) < 0 || max($q[0], $q[1]) > 1) throw new KzBackupError('Ein Bereich im Bild ist ungültig');
        $out[] = array(round((float)$q[0], 4), round((float)$q[1], 4));
    }
    if ($out && (count($out) < $min || count($out) > $max)) throw new KzBackupError('Ein Bereich im Bild ist ungültig');
    return $out;
}

function kz_site($url) {
    $p = parse_url((string)$url);
    return is_array($p) && isset($p['host']) ? strtolower($p['host']) : '';
}

function kz_text($a, $k, $max) { return isset($a[$k]) && is_scalar($a[$k]) ? mb_substr(trim((string)$a[$k]), 0, $max) : ''; }

function kz_topics($list, $kinds) {
    $out = array();
    foreach (is_array($list) ? array_slice($list, 0, 6) : array() as $p) {
        if (!is_array($p) || kz_text($p, 'name', 60) === '' || kz_text($p, 'topic', 200) === '' || preg_match('/[+#]/', $p['topic'])) continue;
        $out[] = array('name' => kz_text($p, 'name', 60), 'topic' => kz_text($p, 'topic', 200), 'field' => kz_text($p, 'field', 60), 'value' => kz_text($p, 'value', 60) === '' ? '1' : kz_text($p, 'value', 60),
                       'kind' => in_array(kz_text($p, 'kind', 10), $kinds, true) ? $p['kind'] : 'state');
        if (isset($p['car']) && is_bool($p['car'])) $out[count($out) - 1]['car'] = $p['car'];
    }
    return $out;
}

/* $b: decoded file, $now: settings that apply. -> array(new settings, names of the cameras whose password has to be entered again).
   A hidden password is only taken over from the present settings if the camera has the same address: it must not be sent anywhere else */
function kz_restore($b, $now) {
    if (!is_array($b) || !isset($b['type'], $b['config']) || $b['type'] !== 'kennzeichen-sicherung' || !is_array($b['config'])) throw new KzBackupError('Das ist keine Sicherung dieses Plugins');
    if (!isset($b['format']) || (int)$b['format'] !== 1) throw new KzBackupError('Die Sicherung stammt von einer neueren Version. Aktualisiere zuerst das Plugin');
    $new = $b['config'];
    kz_plain($new);
    $cfg = $now;
    $missing = array();
    foreach (array('enabled', 'mqtt', 'udp', 'recognition', 'hold_seconds', 'repeat_minutes', 'keep_unknown', 'courier', 'notify', 'pictures', 'journal', 'waste', 'tts') as $k)
        if (array_key_exists($k, $new)) $cfg[$k] = kz_like($now[$k], $new[$k]);
    if (!preg_match('#^[A-Za-z0-9_\-]+(/[A-Za-z0-9_\-]+)*$#', $cfg['mqtt']['prefix'])) $cfg['mqtt']['prefix'] = $now['mqtt']['prefix'];
    if ($cfg['udp']['port'] < 1 || $cfg['udp']['port'] > 65535) $cfg['udp']['port'] = $now['udp']['port'];
    if (isset($new['woist'])) $cfg['woist'] = kz_woist($new['woist']);
    if (isset($new['shelly'])) $cfg['shelly'] = kz_shelly($new['shelly']);
    if (!preg_match('/^[a-z0-9_]{0,40}$/', $cfg['waste']['place'])) $cfg['waste']['place'] = '';
    foreach (array('own', 'more') as $k) $cfg['courier'][$k] = array_values(array_filter($cfg['courier'][$k], function ($o) { return is_array($o) && isset($o['no']) && is_int($o['no']) && isset($o['words']) && is_array($o['words']) && !array_filter($o['words'], 'is_array')
        && isset($o['plate']) && is_string($o['plate']) && (!isset($o['name']) || is_string($o['name'])) && (!isset($o['category']) || is_string($o['category'])); }));
    $cfg['courier']['off'] = array_values(array_filter($cfg['courier']['off'], 'is_int'));
    foreach (array('zones', 'events') as $k) $cfg['tts'][$k] = array_values(array_filter($cfg['tts'][$k], 'is_array'));
    foreach ($cfg['tts']['zones'] as $z) if (!isset($z['id'], $z['input'], $z['name']) || !is_int($z['id']) || !is_string($z['name']) || !is_string($z['input']) || $z['input'] === '' || preg_match('#[/\\\\]#', $z['input'])) throw new KzBackupError('Eine Audiozone ist ungültig');
    foreach ($cfg['tts']['events'] as $e) if (!isset($e['event'], $e['zones']) || !is_string($e['event']) || !is_array($e['zones']) || isset($e['text']) && !is_string($e['text'])) throw new KzBackupError('Eine Sprachmeldung ist ungültig');
    foreach ($cfg['tts']['quiet']['times'] as $t) if (!is_array($t) || !isset($t['days'], $t['from'], $t['to']) || !is_array($t['days']) || !preg_match('/^\d\d:\d\d$/', (string)$t['from']) || !preg_match('/^\d\d:\d\d$/', (string)$t['to'])) throw new KzBackupError('Eine Sperrzeit ist ungültig');
    if (isset($new['trigger_key']) && is_string($new['trigger_key']) && preg_match('/^[0-9a-f]{24}$/', $new['trigger_key'])) $cfg['trigger_key'] = $new['trigger_key'];
    // warnings that were confirmed; the privacy statement itself has to be confirmed on this LoxBerry
    foreach (array('plates', 'unknown', 'tts') as $k) $cfg['consent'][$k] = isset($new['consent'][$k]) && is_numeric($new['consent'][$k]) ? (int)$new['consent'][$k] : 0;
    // phones: those that are set up now stay as they are, so a locked one does not come back
    if (isset($new['phones']) && empty($now['phones']['list'])) { $cfg['phones'] = kz_phones($new['phones']); $cfg['consent']['phones'] = isset($new['consent']['phones']) && is_numeric($new['consent']['phones']) ? (int)$new['consent']['phones'] : 0; }
    if (empty($cfg['consent']['phones'])) $cfg['phones']['enabled'] = false;
    if (!$cfg['consent']['unknown']) $cfg['keep_unknown'] = false;
    if (!$cfg['consent']['tts']) $cfg['tts']['enabled'] = false;

    $here = array();
    foreach ($now['cameras'] as $c) $here[$c['id']] = $c;
    $cfg['cameras'] = $ids = array();
    foreach (isset($new['cameras']) && is_array($new['cameras']) ? $new['cameras'] : array() as $c) {
        $id = is_array($c) ? kz_text($c, 'id', 30) : '';
        if (!preg_match('/^[a-z0-9_]{1,20}$/', $id) || $id === 'status' || $id === 'service' || isset($ids[$id])) throw new KzBackupError('Eine Kamera hat eine ungültige Kennung');
        $ids[$id] = true;
        $url = kz_text($c, 'url', 500);
        if (!preg_match('#^(https?|rtsp)://[^\s"\'<>@]+$#i', $url) || kz_site($url) === '') throw new KzBackupError("Kamera $id: Adresse ungültig");
        $old = isset($here[$id]) && kz_site($here[$id]['url']) === kz_site($url) ? $here[$id] : null;
        $lost = false;
        $secret = function ($v, $was) use (&$lost) {
            if (!is_string($v) || $v === '') return '';
            if (strpos($v, KZ_HIDDEN) === false) return $v;
            if ($was !== null && $was !== '') return $was;
            $lost = true;
            return $v === KZ_HIDDEN ? '' : str_replace(KZ_HIDDEN, '', $v);
        };
        $video = kz_text($c, 'video', 500);
        if ($video !== '' && !preg_match('#^rtsp://[^\s"\'<>@]+$#i', $video)) $video = '';
        $hide = $views = array();
        foreach (isset($c['hide']) && is_array($c['hide']) ? $c['hide'] : array() as $a) { $a = kz_points($a, 3, 44); if ($a) $hide[] = $a; }
        foreach (isset($c['hide_views']) && is_array($c['hide_views']) ? $c['hide_views'] : array() as $v) if (is_array($v) && count($v) === 576 && !array_filter($v, function ($n) { return !is_int($n) || $n < 0 || $n > 255; })) $views[] = array_values($v);
        $n = array('id' => $id, 'name' => kz_text($c, 'name', 60) ?: $id, 'url' => $secret($url, $old ? $old['url'] : null), 'user' => kz_text($c, 'user', 100), 'password' => substr($secret(isset($c['password']) ? $c['password'] : '', $old && isset($old['password']) ? $old['password'] : null), 0, 200),
                   'roi' => kz_shape(isset($c['roi']) ? $c['roi'] : null), 'zone' => kz_shape(isset($c['zone']) ? $c['zone'] : null), 'areas' => kz_areas(isset($c['areas']) ? $c['areas'] : array()), 'ground' => kz_points(isset($c['ground']) ? $c['ground'] : array(), 3, 40) ?: null,
                   'video' => $secret($video, $old && !empty($old['video']) && kz_site($old['video']) === kz_site($video) ? $old['video'] : null), 'watch' => kz_topics(isset($c['watch']) ? $c['watch'] : array(), array('event', 'alarm', 'state')), 'onvif' => !empty($c['onvif']), 'motion' => null, 'focus' => null,
                   'hide' => $hide, 'hide_views' => array_slice($views, -6), 'hide_skip' => !$hide && isset($c['hide_skip']) && is_numeric($c['hide_skip']) ? (int)$c['hide_skip'] : 0,
                   'hide_show' => $hide && isset($c['hide_show']) && is_numeric($c['hide_show']) ? (int)$c['hide_show'] : 0);
        $n['hide_ask'] = !$hide && !$n['hide_skip'] && !empty($c['hide_ask']);
        if (isset($c['motion']) && is_array($c['motion'])) $n['motion'] = array('on' => !empty($c['motion']['on']), 'level' => isset($c['motion']['level']) ? max(1, min(3, (int)$c['motion']['level'])) : 2);
        if (isset($c['focus']) && is_array($c['focus'])) {
            $f = $c['focus'];
            $how = in_array(kz_text($f, 'how', 10), array('instar', 'onvif', 'url'), true) ? $f['how'] : '';
            $u = kz_text($f, 'url', 500);
            if ($u !== '' && (!preg_match('#^https?://[^\s"\'<>@]+$#i', $u) || kz_site($u) !== kz_site($url))) { $u = ''; if ($how === 'url') $how = ''; }
            $was = $old && isset($old['focus']) && is_array($old['focus']) ? $old['focus'] : array();
            $n['focus'] = array('watch' => !empty($f['watch']), 'auto' => !empty($f['watch']) && !empty($f['auto']), 'how' => $how, 'url' => $secret($u, isset($was['url']) ? $was['url'] : null), 'user' => kz_text($f, 'user', 100),
                                'password' => kz_text($f, 'user', 100) === '' ? '' : substr($secret(isset($f['password']) ? $f['password'] : '', isset($was['password']) ? $was['password'] : null), 0, 200));
        }
        if ($lost) $missing[] = $n['name'];
        $cfg['cameras'][] = $n;
    }
    if (count($cfg['cameras']) > 8) throw new KzBackupError('Höchstens 8 Kameras');

    $cfg['vehicles'] = $ids = array();
    foreach (isset($new['vehicles']) && is_array($new['vehicles']) ? $new['vehicles'] : array() as $v) {
        $id = is_array($v) && isset($v['id']) && is_int($v['id']) ? $v['id'] : 0;
        $norm = is_array($v) ? preg_replace('/[^A-Z0-9]/', '', strtr(strtoupper(kz_text($v, 'plate', 15)), array('Ä' => 'A', 'Ö' => 'O', 'Ü' => 'U', 'ä' => 'A', 'ö' => 'O', 'ü' => 'U'))) : '';
        if ($id < 1 || isset($ids[$id]) || kz_text($v, 'name', 40) === '' || strlen($norm) < 4 || strlen($norm) > 10) throw new KzBackupError('Ein Fahrzeug ist ungültig');
        $ids[$id] = true;
        $n = array('id' => $id, 'name' => kz_text($v, 'name', 40), 'plate' => kz_text($v, 'plate', 15), 'enabled' => !empty($v['enabled']), 'words' => kz_words(isset($v['words']) && is_array($v['words']) ? $v['words'] : array()));
        $skip = array();
        foreach (isset($v['skip']) && is_array($v['skip']) ? $v['skip'] : array() as $w) $skip = array_merge($skip, kz_words(array($w)));
        if ($skip) $n['skip'] = array_slice($skip, 0, 30);
        if (isset($v['access']) && is_array($v['access'])) {
            $a = $v['access'];
            $proofs = kz_topics(isset($a['proofs']) ? $a['proofs'] : array(), array('event', 'state'));
            $mode = in_array(kz_text($a, 'mode', 10), array('all', 'any', 'one', 'plate'), true) ? $a['mode'] : 'all';
            $n['access'] = array('flash' => !empty($a['flash']), 'output' => !empty($a['output']) && ($proofs || $mode === 'plate'), 'close' => !empty($a['close']) && ($proofs || $mode === 'plate'), 'spot' => !empty($a['spot']), 'mode' => $mode, 'proofs' => $proofs);
        }
        $cfg['vehicles'][] = $n;
    }
    if (count($cfg['vehicles']) > 30) throw new KzBackupError('Höchstens 30 Fahrzeuge');
    return array($cfg, $missing);
}

// entries of the file added to those that are there; $pic tells whether the picture of an entry still exists
function kz_restore_journal($b, $now, $pic, $most) {
    $events = array('arrived', 'left', 'stopped', 'delivered', 'passed', 'here', 'gone', 'by', 'lettering', 'flash');
    $rows = $wrong = array();
    foreach ($now as $e) $rows[isset($e['k']) ? $e['k'] : 'x' . count($rows)] = $e;
    foreach (isset($b['journal']) && is_array($b['journal']) ? $b['journal'] : array() as $e) {
        if (!is_array($e)) continue;
        kz_plain($e);
        if (!isset($e['k'], $e['ts'], $e['event'], $e['camera'], $e['vehicle']) || !preg_match('/^[0-9a-f]{8}$/', (string)$e['k']) || isset($rows[$e['k']]) || !is_int($e['ts']) || !in_array($e['event'], $events, true)
            || !preg_match('/^[a-z0-9_]{1,20}$/', (string)$e['camera']) || !is_string($e['vehicle'])) continue;
        $n = array('ts' => $e['ts'], 'camera' => $e['camera'], 'k' => $e['k'], 'id' => isset($e['id']) && is_int($e['id']) ? $e['id'] : 0, 'vehicle' => $e['vehicle'], 'event' => $e['event']);
        if (isset($e['seconds']) && is_numeric($e['seconds'])) $n['seconds'] = $e['seconds'] + 0;
        if (isset($e['service']) && is_int($e['service'])) $n['service'] = $e['service'];
        foreach (array('text', 'category', 'by', 'how', 'light', 'way', 'area') as $k) if (isset($e[$k]) && is_string($e[$k])) $n[$k] = $e[$k];
        foreach (array('plate', 'person') as $k) if (isset($e[$k]) && $e[$k] === true) $n[$k] = true;
        if (isset($e['conf']) && is_int($e['conf']) && $e['conf'] > 0 && $e['conf'] <= 100) $n['conf'] = $e['conf'];
        if (isset($e['proofs']) && is_array($e['proofs'])) foreach ($e['proofs'] as $p) if (is_array($p) && isset($p['name']) && is_string($p['name'])) $n['proofs'][] = array('name' => $p['name'], 'ok' => !empty($p['ok']));
        if (isset($e['pic']) && is_string($e['pic']) && preg_match('/^\d{1,12}_[0-9a-f]{8}\.jpg$/', $e['pic']) && $pic($e['pic'])) $n['pic'] = $e['pic'];
        $rows[$e['k']] = $n;
        if (isset($b['wrong'][$e['k']]) && is_array($b['wrong'][$e['k']])) $wrong[$e['k']] = array('ts' => isset($b['wrong'][$e['k']]['ts']) ? (int)$b['wrong'][$e['k']]['ts'] : 0, 'note' => kz_text($b['wrong'][$e['k']], 'note', 80));
    }
    $rows = array_values($rows);
    usort($rows, function ($x, $y) { return $y['ts'] - $x['ts']; });
    return array(array_slice($rows, 0, $most), $wrong);
}
