// stream_walk: two starts read the same byte differently. From `s1` the byte at `s2` is the
// argument of command 4; from `s2` it is a command
BasicUpstart2(start)
.label p = $fb
start:  lda $02
        beq a
        lda #<s2
        sta p
        lda #>s2
        sta p+1
        jmp run
a:      lda #<s1
        sta p
        lda #>s1
        sta p+1
run:    jsr fetch
        cmp #4
        beq show
        rts
show:   jsr fetch
        sta $d020
        jmp run
fetch:  ldy #0
        lda (p),y
        inc p
        bne f1
        inc p+1
f1:     rts
s1:     .byte 4
s2:     .byte 4, 7, 4, 9, 0
