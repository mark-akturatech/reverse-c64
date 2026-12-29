// routines: a print routine that pulls its return address and reads the zero-terminated text
// after the JSR; the bytes after the call are its arguments, not code
BasicUpstart2(start)
start:  jsr print
        .text "hi"
        .byte 0
        rts
print:  pla
        sta $fb
        pla
        sta $fc
        ldy #1
next:   lda ($fb),y
        beq done
        sta $0400,y
        iny
        bne next
done:   tya
        clc
        adc $fb
        sta $fb
        lda $fc
        adc #0
        pha
        lda $fb
        pha
        rts
