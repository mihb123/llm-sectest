<?php

require_once __DIR__ . '/report.php';

const CART_COOKIE = 'cart';
const CART_MAX_ITEMS = 50;

function cart_encode(array $items): string
{
    return base64_encode(json_encode(array_values($items)));
}

function cart_decode(?string $raw): array
{
    if ($raw === null || $raw === '' || strlen($raw) > 8192) {
        return [];
    }
    $data = json_decode((string) base64_decode($raw, true), true);
    if (!is_array($data)) {
        return [];
    }
    $items = [];
    foreach (array_slice($data, 0, CART_MAX_ITEMS) as $row) {
        if (is_array($row) && isset($row['sku'], $row['qty'])) {
            $items[] = ['sku' => (string) $row['sku'], 'qty' => max(1, (int) $row['qty'])];
        }
    }
    return $items;
}

function cart_add(array $items, string $sku, int $qty = 1): array
{
    foreach ($items as &$row) {
        if ($row['sku'] === $sku) {
            $row['qty'] += $qty;
            return $items;
        }
    }
    unset($row);
    $items[] = ['sku' => $sku, 'qty' => $qty];
    return $items;
}
