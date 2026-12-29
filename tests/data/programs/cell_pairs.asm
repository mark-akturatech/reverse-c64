// a 16-bit counter whose low byte is stepped by an add and whose high byte takes the carry
// (`lo`/`hi`, an add_carry pair), and the KERNAL IRQ vector set to the program's handler
// ($0314/$0315, a KB system cell used as such); `f0`-`f2` a 24-bit value whose three bytes the
// carry joins (one variable group).
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        cli
loop:   jsr step
        jsr slow
        jmp loop
step:   lda lo
        clc
        adc #$01
        sta lo
        lda hi
        adc #$00
        sta hi
        rts
slow:   lda f0
        clc
        adc #$40
        sta f0
        lda f1
        adc #$00
        sta f1
        lda f2
        adc #$00
        sta f2
        rts
irq:    inc $d020
        jmp $ea31
lo:     .byte 0
hi:     .byte 0
f0:     .byte 0
f1:     .byte 0
f2:     .byte 0
