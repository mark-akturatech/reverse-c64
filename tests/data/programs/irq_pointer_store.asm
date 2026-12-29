// irq model: the handler sets `flag` through a pointer with a known value. A handler's store
// through `(zp),y` or `(zp,x)` was not among the cells interrupt code writes, so the handler's
// next entry and the main line both read `flag` as $00, the fall-through to `seen` was called
// infeasible and the walk dropped it, though the second interrupt runs it.
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        lda #<flag
        sta $fb
        lda #>flag
        sta $fc
        cli
loop:   jmp loop
irq:    lda flag
        beq count
seen:   inc $d020
        inc $d021
        jmp out
count:  ldy #$00
        lda #$01
        sta ($fb),y
out:    jmp $ea31
flag:   .byte 0
