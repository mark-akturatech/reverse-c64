// split_sprites: the Archon shape. Frames are 54 bytes (18 rows); a word table holds the start
// of each piece's three frames (`set_a + i * 162`), and its last two entries point at a second,
// disjoint set. `copy` adds a frame offset and copies 54 bytes into the shape at $3000, which
// sprite 0 shows. One sprite set per run, the table entries are its groups
BasicUpstart2(start)
.label p = $fb
.label q = $fd
start:  lda #$c0
        sta $07f8
        lda #1
        sta $d015
        ldx #4
s1:     jsr init
        dex
        bpl s1
        lda #54
        sta len
main:   ldx $02
        lda $03
        jsr copy
        jmp main
init:   txa
        asl
        tay
        lda bases,y
        sta src_lo,x
        lda bases+1,y
        sta src_hi,x
        rts
copy:   and #3
        asl
        tay
        lda offs,y
        clc
        adc src_lo,x
        sta p
        lda src_hi,x
        adc offs+1,y
        sta p+1
        lda #<$3000
        sta q
        lda #>$3000
        sta q+1
        ldy #0
c1:     lda (p),y
        sta (q),y
        iny
        cpy len
        bcc c1
        rts
len:    .byte 0
src_lo: .fill 5, 0
src_hi: .fill 5, 0
bases:  .word set_a, set_a + 162, set_a + 324, set_b, set_b + 162
offs:   .word 0, 54, 108, 0
set_a:  .fill 486, (i * 7) & $ff | 1
gap:    .fill 40, 0
set_b:  .fill 324, (i * 5) & $ff | 2
