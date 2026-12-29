// accessors (offset tables): frames on a grid. As off_sprite_frames, but the frame offset
// table also holds an offset off the 54-byte grid (8) and the length cell is 54 or 200:
// another table's frames go through the same code. The extent is the 54-byte frames only
BasicUpstart2(start)
.label p = $fb
.label q = $fd
start:  ldx #1
s1:     jsr init
        dex
        bpl s1
        lda #54
        sta len
main:   lda $04
        bne m1
        lda #200
        sta len
m1:     ldx $02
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
copy:   and #7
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
offs:   .word 0, 54, 108, 162, 8, 0, 54, 108
icons_a: .fill 216, i & $ff
icons_b: .fill 216, (i * 3) & $ff
