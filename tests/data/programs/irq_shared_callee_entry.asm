// irq shared callee: mainline and the handler both call `show`. The handler's run of it has I
// set and cannot be interrupted; the first round without the model reads `seen` (which the
// handler writes) as unknown in mainline, so `copy` is unknown once. The handler's entry must
// not keep that unknown through its own run of the shared callees: `copy` is $00 or $05.
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        lda #0
        sta seen
        sta copy
        cli
loop:   lda seen
        sta copy
        jsr show
        jmp loop
show:   jsr put
        rts
put:    lda copy
        sta $0400
        rts
irq:    lda #5
        sta seen
        jsr show
        jmp $ea31
seen:   .byte 0
copy:   .byte 0
