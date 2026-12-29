// smoke run: a snapshot that prints a word on the screen and then spins in a main loop kept
// apart at $5000, so a pruned build can lose the loop alone
* = $4000
start:  sei
        ldx #0
print:  lda word,x
        sta $0400,x
        inx
        cpx #5
        bne print
        jmp main
word:   .byte $13, $0d, $0f, $0b, $05          // "SMOKE" in screen codes
* = $5000
main:   inc $d020
        jmp main
