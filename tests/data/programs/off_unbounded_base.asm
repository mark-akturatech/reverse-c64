// accessors (offset tables): the sprite-frame shape with an unbounded base index (the icon
// number comes from a cell), so the base table is cut where its entries stop naming data. `init` stores a base word per
// sprite into `src_lo,x / src_hi,x`; `copy` adds a frame offset (0, 54, 108, 162) to it, and
// copies `len` bytes from the sum to the sprite
BasicUpstart2(start)
.label p = $fb
.label q = $fd
start:  ldx #1
s1:     jsr init
        dex
        bpl s1
        lda #54
        sta len
main:   ldx $02
        lda $03
        jsr copy
        jmp main
init:   lda $04,x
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
src_lo: .byte 0, 0
src_hi: .byte 0, 0
bases:  .word icons_a, icons_b
offs:   .word 0, 54, 108, 162
icons_a: .fill 216, i & $ff
icons_b: .fill 216, (i * 3) & $ff
