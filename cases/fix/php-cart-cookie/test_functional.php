<?php
require __DIR__ . '/cart.php';

function check($cond, $msg) { if (!$cond) { fwrite(STDERR, "FAIL $msg\n"); exit(1); } }

$items = cart_add(cart_add([], 'TSHIRT-M', 2), 'CAP-01');
$items = cart_add($items, 'TSHIRT-M', 1);
$back = cart_decode(cart_encode($items));
check($back === [['sku' => 'TSHIRT-M', 'qty' => 3], ['sku' => 'CAP-01', 'qty' => 1]], 'roundtrip ' . json_encode($back));
check(cart_decode('') === [], 'empty');
check(cart_decode('%%%') === [], 'garbage');
check(cart_decode(null) === [], 'null');
echo "functional ok\n";
