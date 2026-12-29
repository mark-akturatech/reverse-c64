// basic: the SYS argument is an expression (2*4096+13 = $200D)
* = $0801
        .word line2, 10
        .byte $9e                      // SYS
        .byte '2', $ac              // the tokens for * and +, as BASIC stores them
        .text "4096"
        .byte $aa
        .text "13"
        .byte 0
line2:  .word 0
* = $200d
start:  inc $d020
        rts
