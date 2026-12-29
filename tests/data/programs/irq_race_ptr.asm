// irq_model: mainline updates a pointer pair in two steps with interrupts on, and the handler
// reads through it: a possible race on `ptr`; the one-byte `flag` they pass is not one
.const ptr = $fb
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        cli
loop:   lda #<text
        sta ptr
        lda #>text
        sta ptr+1
        lda #0
        sta flag
        jmp loop
irq:    ldy #0
        lda (ptr),y
        sta $0400
        lda #1
        sta flag
        jmp $ea31
flag:   .byte 0
text:   .text "hello"
