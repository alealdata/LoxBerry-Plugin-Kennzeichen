<?php
// stand-in for the LoxBerry library, only for the tests
$t = getenv('KZ_TEST');
define('LBHOMEDIR', $t); define('LBPCONFIGDIR', $t); define('LBPDATADIR', $t); define('LBPLOGDIR', $t); define('LBPBINDIR', $t . '/kzptest');
class LBSystem { static function get_localip() { return '127.0.0.1'; } }
