// accessors (offset tables): the copy length is 54 at one writer and 255 at another, so the
// extents take the longer one and are inferred
BasicUpstart2(start)
.label p = $fb
start:  lda #54
        ldx $02
        beq s1
        lda #255
s1:     sta len
        lda $03
        and #1
        asl
        tay
        lda offs,y
        clc
        adc #<data
        sta p
        lda offs+1,y
        adc #>data
        sta p+1
        ldy #0
c1:     lda (p),y
        sta $0400,y
        iny
        cpy len
        bcc c1
        rts
len:    .byte 0
offs:   .word 0, 54
data:   .fill 320, (i * 7) & $ff
