<?php

class ExportFile
{
    public $path;

    public function __construct(string $path)
    {
        $this->path = $path;
    }

    public function write(string $csv): void
    {
        file_put_contents($this->path, $csv);
    }

    public function __destruct()
    {
        if ($this->path !== null && is_file($this->path)) {
            unlink($this->path);
        }
    }
}
