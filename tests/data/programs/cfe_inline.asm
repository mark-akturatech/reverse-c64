// `print` reads a zero-terminated string after its JSR and returns past it: the code after
// the string is where the call comes back, proven by running `print` from the call site.
BasicUpstart2(start)
start:  jsr print
        .text "HI"
        .byte 0
        inc $d020
        jmp start
print:  pla
        sta $fb
        pla
        sta $fc
        ldy #1
lp:     lda ($fb),y
        beq done
        sta $0400,y
        iny
        bne lp
done:   tya
        clc
        adc $fb
        tax
        lda $fc
        adc #0
        pha
        txa
        pha
        rts
