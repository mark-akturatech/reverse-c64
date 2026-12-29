// cartridge, Ultimax mode (EXROM 1, GAME 0): 8K of ROMH at $E000 with the reset vector; the
// VIC-II fetches $3000-$3FFF of every bank from this ROM's $F000-$FFFF
* = $e000
start:  sei
        lda #$1c
        sta $d018
loop:   inc $d020
        jmp loop
* = $f000 "chars"
        .fill $800, i & $ff
* = $fffa
        .word start, start, start
