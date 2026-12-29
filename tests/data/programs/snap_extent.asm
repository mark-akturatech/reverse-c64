// snapshot: one class of extent per part. The code reads a table (program), sets the eight
// sprite positions through `sta $d000,y` with I/O banked in (the RAM under $D000 is not
// state), leaves a run of zeroes nothing reads (fill) and a block of bytes no evidence
// explains (unexplained, which the pruned build still keeps)
* = $4000
start:  ldy #$0f
loop:   lda table,y
        sta $d000,y
        dey
        bpl loop
        jmp start
table:  .byte 10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120, 130, 140, 150, 160
* = $5000
odd:    .byte $3b, $91, $07, $c4, $5e, $22, $f0, $18, $a7, $6d, $02, $b9, $44, $e3, $7c, $15
