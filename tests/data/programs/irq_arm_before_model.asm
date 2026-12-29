// state: the main line stores through a pointer it reads from the timer, so `flag` is not
// known where the handler can be taken, and the handler's `BEQ` goes both ways. In the round
// the handler is first walked the interrupt model had not seen it: it started from the seed,
// `flag` read $00 there, the fall-through was called infeasible, the walk dropped `seen` and
// put it back two rounds later. No arm is called there until the model has seen the handler.
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        lda $dc04
        sta $fb
        lda $dc05
        sta $fc
        ldy #$00
        lda #$01
        sta ($fb),y
        cli
loop:   jmp loop
irq:    lda flag
        beq count
seen:   inc $d020
        inc $d021
        jmp out
count:  inc ticks
out:    jmp $ea31
flag:   .byte 0
ticks:  .byte 0
