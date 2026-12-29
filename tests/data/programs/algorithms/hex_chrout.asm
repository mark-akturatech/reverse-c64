// KB snippet text-output/print-a-16-bit-value-as-four-hex-digits-via-chrout (a monitor
// listing at $0B14), converted to KickAssembler: labels for the addresses it jumps to,
// the address and byte columns dropped. Harness: the value in A and X, a call.
BasicUpstart2(start)
start:  lda #$34
        ldx #$12
        jsr hex16
        rts
hex16:  pha
        txa
        jsr hex8       // display 2 character hex number in A
        pla
hex8:   pha
        lsr
        lsr
        lsr
        lsr
        jsr hex1       // display 1 character hex number
        pla
        and #$0f
hex1:   cmp #$0a
        bcc digit      // if number then branch
        adc #$06
digit:  adc #$30
        jmp $ffd2      // output character
