// idioms: a minimal LZ-style unpacker. A control byte is a literal count or, with bit 7 set,
// a match length whose bytes are copied from behind the write pointer
BasicUpstart2(start)
.label src = $fb
.label dst = $fd
.label from = $f9
start:  lda #<packed
        sta src
        lda #>packed
        sta src+1
        lda #<$4000
        sta dst
        lda #>$4000
        sta dst+1
        jsr unpack
        rts
unpack: ldy #0
        lda (src),y
        beq done
        bmi match
        tax
        jsr next
lit:    lda (src),y
        sta (dst),y
        jsr next
        jsr bump
        dex
        bne lit
        jmp unpack
match:  and #$7f
        tax
        jsr next
        lda dst
        sec
        sbc (src),y
        sta from
        lda dst+1
        sbc #0
        sta from+1
        jsr next
copy:   lda (from),y
        sta (dst),y
        inc from
        bne c1
        inc from+1
c1:     jsr bump
        dex
        bne copy
        jmp unpack
done:   rts
next:   inc src
        bne n1
        inc src+1
n1:     rts
bump:   inc dst
        bne b1
        inc dst+1
b1:     rts
packed: .byte 3, 1, 2, 3, $84, 3, 2, 9, 9, 0
