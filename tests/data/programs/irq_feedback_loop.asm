// irq feedback: a mutual dependency: the handler writes to `echo` what mainline last put in
// `last`, and mainline copies `echo` back into `last`; the rounds must settle
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        lda #0
        sta last
        sta echo
        cli
loop:   lda echo
        and #$03
        sta last
        jmp loop
irq:    lda last
        sta echo
        jmp $ea31
last:   .byte 0
echo:   .byte 0
