<?php
require_once "loxberry_web.php";
require_once "common.php";
ini_set('display_errors', '0');

$tabs = array('overview' => 'Übersicht', 'wizard' => 'Assistent', 'cameras' => 'Kameras', 'vehicles' => 'Fahrzeuge', 'journal' => 'Kommen & Gehen', 'loxone' => 'Loxone', 'speech' => 'Sprache', 'adapters' => 'Adapter', 'settings' => 'Einstellungen', 'help' => 'Hilfe');
$tab = isset($_GET['tab']) && is_string($_GET['tab']) && isset($tabs[$_GET['tab']]) ? $_GET['tab'] : 'overview';
$navbar = array();
$i = 1;
foreach ($tabs as $k => $label) {
    $navbar[$i] = array('Name' => $label, 'URL' => 'index.php?tab=' . $k);
    if ($k == $tab) $navbar[$i]['active'] = true;
    $i++;
}
LBWeb::lbheader("Kennzeichenerkennung", "", "help.html");
$ms = array();
foreach (LBSystem::get_miniservers() as $n => $m) $ms[(string)$n] = array('name' => $m['Name'], 'ip' => $m['IPAddress']);
$pd = method_exists('LBSystem', 'plugindata') ? LBSystem::plugindata() : null;
$version = is_array($pd) && !empty($pd['PLUGINDB_VERSION']) ? $pd['PLUGINDB_VERSION'] : '?';
$js = JSON_HEX_TAG | JSON_HEX_AMP;
?>
<link rel="stylesheet" href="ui.css?v=<?= h(@filemtime(__DIR__ . '/ui.css')) ?>">
<div id="kz-app"><div id="kz-status"></div><div id="kz-root">Lade …</div></div>
<div id="kz-toast" role="status"></div>
<script>
const TAB = <?= json_encode($tab, $js) ?>;
const TRIGGER_BASE = <?= json_encode('http://' . LBSystem::get_localip() . '/plugins/' . basename(LBPHTMLDIR) . '/trigger.php', $js) ?>;
const MINISERVERS = <?= json_encode($ms, $js) ?>;
const PLUGIN_VERSION = <?= json_encode($version, $js) ?>;
</script>
<script src="ui.js?v=<?= h(@filemtime(__DIR__ . '/ui.js')) ?>"></script>
<?php
LBWeb::lbfooter();
