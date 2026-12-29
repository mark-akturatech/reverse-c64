// A handler (through $0314) that stores a constant into only the low byte of the PC in its
// stack frame: where the interrupted code resumes is not known, so the store stays an open
// question.
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        cli
wait:   jmp wait
irq:    tsx
        lda #$20
        sta $0105,x
        jmp $ea31
