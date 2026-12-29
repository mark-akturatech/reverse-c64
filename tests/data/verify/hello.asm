// Test program for the verify gate: a BASIC stub (10 SYS 2064) and a routine that prints HI.
BasicUpstart2(start)

*=$0810
start:
    ldx #0
loop:
    lda text,x
    beq done
    jsr $ffd2
    inx
    bne loop
done:
    rts
text:
    .text "HI"
    .byte 13, 0
